#!/usr/bin/env python3
"""Paired graph-level comparison of PA-SPF with the existing PFJ baselines.

Requires the project's existing adaptive_mppr.py and potential_ff_mininet.py.
This is an offline route-load experiment, not Mininet packet-level evidence.
Python 3.8+ compatible.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import networkx as nx

import plane_aware_spf as pa
import adaptive_mppr
import potential_ff_mininet as base


def write_csv(path: Path, rows: Sequence[dict]) -> None:
    if not rows:
        return
    fields = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def legacy_metrics(graph, routes, flows, classes, demand, capacity):
    result = adaptive_mppr.evaluate_assignment(
        graph, routes, flows, classes,
        [demand] * len(flows), capacity
    )
    return {
        "max_util": result["max_directed_link_utilization"],
        "over_capacity_links": result["over_capacity_directed_links"],
        "sum_squared_util": result["sum_squared_directed_utilization"],
        "total_hops": result["total_hops"],
        "mean_stretch": result["mean_stretch"],
    }


def bootstrap_mean_ci(values: Sequence[float], seed: int, reps: int = 4000):
    if not values:
        return "", ""
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(reps):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / float(n))
    means.sort()
    lo = means[int(0.025 * (reps - 1))]
    hi = means[int(0.975 * (reps - 1))]
    return lo, hi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topology-json", default="input/topology.json")
    parser.add_argument("--switches", type=int, default=30)
    parser.add_argument("--planes", type=int, default=2)
    parser.add_argument("--degree-per-plane", type=int, default=3)
    parser.add_argument("--topology-seed", type=int, default=20261219)
    parser.add_argument("--classes", type=int, default=4)
    parser.add_argument("--trees-per-plane", type=int, default=8)
    parser.add_argument("--trials", type=int, default=500)
    parser.add_argument("--flows", type=int, default=6)
    parser.add_argument("--demand-mbps", type=float, default=90.0)
    parser.add_argument("--capacity-mbps", type=float, default=100.0)
    parser.add_argument("--epsilon", type=float, default=1.5)
    parser.add_argument("--stretch-cap", type=float, default=1.25)
    parser.add_argument("--traffic-seed", type=int, default=920261220)
    parser.add_argument("--max-paths-per-scope", type=int, default=64)
    parser.add_argument("--out", default="pa_spf_paired_screen")
    args = parser.parse_args()

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    topo_path = Path(args.topology_json)
    if topo_path.exists():
        graph, planes = pa.load_topology_json(topo_path)
        # Verify the topology is still the expected factorization and record its hashable edge sets.
        topo_source = str(topo_path.resolve())
    else:
        graph, planes, attempts = pa.generate_factorized_graph(
            args.switches, args.degree_per_plane, args.planes, args.topology_seed
        )
        topo_source = "generated"

    topo_summary = pa.validate_factorization(graph, planes)
    if graph.number_of_nodes() != args.switches:
        raise ValueError("--switches does not match the loaded topology")

    # Verify the existing project's generator produces the exact same graph.
    project_graph, project_planes, project_attempts = base.generate_factorized_graph(
        args.switches, args.degree_per_plane, args.planes, args.topology_seed
    )
    union_matches = ({pa.norm_edge(u, v) for u, v in project_graph.edges()} ==
                     {pa.norm_edge(u, v) for u, v in graph.edges()})
    plane_matches = (len(project_planes) == len(planes) and all(
        {pa.norm_edge(u, v) for u, v in project_planes[i].edges()} ==
        {pa.norm_edge(u, v) for u, v in planes[i].edges()}
        for i in range(len(planes))
    ))
    if not union_matches or not plane_matches:
        raise RuntimeError(
            "The existing project generator does not reproduce the loaded PFJ "
            "union and each plane exactly. Use the matching NetworkX version and seed."
        )

    seed = args.topology_seed
    shortest = base.build_shortest_path_routes(graph, 1, seed + 11)
    ecmp = base.build_shortest_path_routes(graph, args.classes, seed + 23)
    mppr = base.build_mppr_routes(
        graph, planes, args.classes, args.trees_per_plane, seed + 37
    )
    la = adaptive_mppr.build_la_spf_mppr_routes(
        graph, planes, args.classes, args.epsilon, seed + 11
    )

    rng = random.Random(args.traffic_seed)
    rows = []
    overload_by_trial: Dict[str, List[int]] = {}
    maxutil_by_trial: Dict[str, List[float]] = {}
    sumsq_by_trial: Dict[str, List[float]] = {}
    algorithms = ["shortest", "ecmp_cyclic", "original_mppr_cyclic",
                  "la_spf_mppr", "plane_aware_spf"]
    for name in algorithms:
        overload_by_trial[name] = []
        maxutil_by_trial[name] = []
        sumsq_by_trial[name] = []

    for trial in range(args.trials):
        nodes = list(graph.nodes())
        rng.shuffle(nodes)
        flows = [(nodes[2 * i], nodes[2 * i + 1]) for i in range(args.flows)]
        cyclic = [(i + trial) % args.classes for i in range(args.flows)]

        selected, trace = adaptive_mppr.select_flow_classes_greedy(
            graph, la, flows, [args.demand_mbps] * len(flows),
            args.capacity_mbps, args.stretch_cap
        )
        pa_assignments, pa_summary = pa.greedy_assign_paths(
            graph, planes, flows, args.demand_mbps, args.capacity_mbps,
            args.stretch_cap, args.max_paths_per_scope
        )

        trial_policies = {
            "shortest": (shortest, [0] * len(flows), None),
            "ecmp_cyclic": (ecmp, cyclic, None),
            "original_mppr_cyclic": (mppr, cyclic, None),
            "la_spf_mppr": (la, selected, None),
        }
        for name, (route_table, classes, _) in trial_policies.items():
            met = legacy_metrics(
                graph, route_table, flows, classes,
                args.demand_mbps, args.capacity_mbps
            )
            assignments = "-".join(str(x) for x in classes)
            row = {
                "trial": trial,
                "algorithm": name,
                "flows": ";".join("%d-%d" % x for x in flows),
                "assignments": assignments,
                "max_directed_utilization": met["max_util"],
                "overloaded_directed_links": met["over_capacity_links"],
                "workload_overloaded": int(met["max_util"] > 1.0),
                "sum_squared_directed_utilization": met["sum_squared_util"],
                "total_hops": met["total_hops"],
                "mean_stretch": met["mean_stretch"],
            }
            rows.append(row)
            overload_by_trial[name].append(row["workload_overloaded"])
            maxutil_by_trial[name].append(row["max_directed_utilization"])
            sumsq_by_trial[name].append(row["sum_squared_directed_utilization"])

        pa_row = {
            "trial": trial,
            "algorithm": "plane_aware_spf",
            "flows": ";".join("%d-%d" % x for x in flows),
            "assignments": ";".join(str(x["mode"]) for x in pa_assignments),
            "max_directed_utilization": pa_summary["max_util"],
            "overloaded_directed_links": pa_summary["over_capacity_links"],
            "workload_overloaded": int(pa_summary["max_util"] > 1.0),
            "sum_squared_directed_utilization": pa_summary["sum_squared_util"],
            "total_hops": pa_summary["total_hops"],
            "mean_stretch": pa_summary["mean_stretch"],
            "plane_assigned_flows": pa_summary["plane_assigned_flows"],
        }
        rows.append(pa_row)
        overload_by_trial["plane_aware_spf"].append(pa_row["workload_overloaded"])
        maxutil_by_trial["plane_aware_spf"].append(pa_row["max_directed_utilization"])
        sumsq_by_trial["plane_aware_spf"].append(pa_row["sum_squared_directed_utilization"])

    write_csv(out / "paired_graph_screen_runs.csv", rows)

    summary_rows = []
    for name in algorithms:
        data = [r for r in rows if r["algorithm"] == name]
        summary_rows.append({
            "algorithm": name,
            "trials": len(data),
            "workloads_with_overload_pct": 100.0 * statistics.mean(overload_by_trial[name]),
            "mean_max_directed_utilization": statistics.mean(maxutil_by_trial[name]),
            "mean_over_capacity_directed_links": statistics.mean(
                r["overloaded_directed_links"] for r in data
            ),
            "mean_sum_squared_directed_utilization": statistics.mean(sumsq_by_trial[name]),
            "mean_total_hops": statistics.mean(r["total_hops"] for r in data),
            "mean_stretch": statistics.mean(r["mean_stretch"] for r in data),
            "mean_plane_assigned_flows": statistics.mean(
                r.get("plane_assigned_flows", 0) for r in data
            ) if name == "plane_aware_spf" else "",
        })
    write_csv(out / "paired_graph_screen_summary.csv", summary_rows)

    paired_rows = []
    pa_over = overload_by_trial["plane_aware_spf"]
    pa_util = maxutil_by_trial["plane_aware_spf"]
    pa_sumsq = sumsq_by_trial["plane_aware_spf"]
    for idx, name in enumerate(algorithms[:-1]):
        base_over = overload_by_trial[name]
        diff_over = [a - b for a, b in zip(pa_over, base_over)]
        diff_util = [a - b for a, b in zip(pa_util, maxutil_by_trial[name])]
        diff_sumsq = [a - b for a, b in zip(pa_sumsq, sumsq_by_trial[name])]
        over_ci = bootstrap_mean_ci(diff_over, args.traffic_seed + 101 + idx)
        util_ci = bootstrap_mean_ci(diff_util, args.traffic_seed + 211 + idx)
        sq_ci = bootstrap_mean_ci(diff_sumsq, args.traffic_seed + 307 + idx)
        discordant_better = sum(1 for a, b in zip(pa_over, base_over) if a == 0 and b == 1)
        discordant_worse = sum(1 for a, b in zip(pa_over, base_over) if a == 1 and b == 0)
        paired_rows.append({
            "comparison": "plane_aware_spf_minus_" + name,
            "paired_trials": args.trials,
            "overload_incidence_diff_pp": 100.0 * statistics.mean(diff_over),
            "overload_incidence_diff_bootstrap95_low_pp": 100.0 * over_ci[0],
            "overload_incidence_diff_bootstrap95_high_pp": 100.0 * over_ci[1],
            "PA_only_nonoverloaded_workloads": discordant_better,
            "PA_only_overloaded_workloads": discordant_worse,
            "mean_max_utilization_diff": statistics.mean(diff_util),
            "mean_max_utilization_diff_bootstrap95_low": util_ci[0],
            "mean_max_utilization_diff_bootstrap95_high": util_ci[1],
            "mean_sumsq_diff": statistics.mean(diff_sumsq),
            "mean_sumsq_diff_bootstrap95_low": sq_ci[0],
            "mean_sumsq_diff_bootstrap95_high": sq_ci[1],
        })
    write_csv(out / "paired_effects_vs_baselines.csv", paired_rows)

    manifest = {
        "experiment": "Paired graph-level PA-SPF comparison against existing PFJ baselines",
        "topology_source": topo_source,
        "topology_summary": topo_summary,
        "project_generator_rejection_attempts": project_attempts,
        "networkx_version": nx.__version__,
        "parameters": vars(args),
        "traffic_generation": "Same seeded six-flow node-disjoint matrices for every algorithm; Random seed 920261220 by default.",
        "algorithm_definitions": {
            "shortest": "Single destination-rooted SPF arborescence.",
            "ecmp_cyclic": "Four deterministic SPF arborescences with per-flow cyclic class selection; not native OVS SELECT.",
            "original_mppr_cyclic": "Existing plane-potential MPPR-4 with cyclic class selection.",
            "la_spf_mppr": "Existing LA-SPF-MPPR with greedy load-aware class selection and stretch cap.",
            "plane_aware_spf": "All enumerated equal-cost shortest paths in each plane if within stretch cap, plus union-graph shortest paths; greedy assignment by projected peak utilization and sum of squares.",
        },
        "interpretation": "The analysis is route-load screening on one fixed PFJ topology. It is not Mininet throughput, native OVS SELECT packet-level evidence, or a topology-population study. Bootstrap intervals are paired resampling intervals for these generated traffic matrices.",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
    print("Topology:", topo_summary)
    for row in summary_rows:
        print(row)
    print("Paired effects:")
    for row in paired_rows:
        print(row)
    print("Results written to", out)


if __name__ == "__main__":
    main()

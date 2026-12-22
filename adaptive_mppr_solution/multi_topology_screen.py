#!/usr/bin/env python3
"""Multi-topology paired graph-level screen for Plane-Aware SPF.

This script compares PA-SPF with the current PFJ graph-level baselines over
multiple independently generated (seeded) PFJ factorizations. It is an offline
traffic-load model, not packet-level throughput or OVS failover evidence.

Place beside the project's adaptive_mppr.py, potential_ff_mininet.py, and
mppr_mininet_experiment_la_spf.py before running.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import shutil
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Sequence

import networkx as nx
import adaptive_mppr
import potential_ff_mininet as base
import plane_aware_spf as pa

ALGORITHMS = ["shortest", "ecmp_cyclic", "original_mppr_cyclic", "la_spf_mppr", "plane_aware_spf"]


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


def bootstrap_cluster_ci(cluster_values: Sequence[float], seed: int, reps: int = 10000):
    """Percentile CI resampling topologies, not individual traffic matrices."""
    rng = random.Random(seed)
    n = len(cluster_values)
    boot = []
    for _ in range(reps):
        sample = [cluster_values[rng.randrange(n)] for _ in range(n)]
        boot.append(statistics.mean(sample))
    boot.sort()
    return boot[int(0.025 * (reps - 1))], boot[int(0.975 * (reps - 1))]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--topologies", type=int, default=10)
    ap.add_argument("--trials-per-topology", type=int, default=200)
    ap.add_argument("--switches", type=int, default=30)
    ap.add_argument("--planes", type=int, default=2)
    ap.add_argument("--degree-per-plane", type=int, default=3)
    ap.add_argument("--classes", type=int, default=4)
    ap.add_argument("--trees-per-plane", type=int, default=8)
    ap.add_argument("--topology-seed", type=int, default=20261219)
    ap.add_argument("--topology-dir", default=None,
                    help="Optional directory of archived topology_XX.json snapshots; if set, skips random graph generation.")
    ap.add_argument("--traffic-seed", type=int, default=920261220)
    ap.add_argument("--demand-mbps", type=float, default=90.0)
    ap.add_argument("--capacity-mbps", type=float, default=100.0)
    ap.add_argument("--stretch-cap", type=float, default=1.25)
    ap.add_argument("--epsilon", type=float, default=1.5)
    ap.add_argument("--max-paths-per-scope", type=int, default=64)
    ap.add_argument("--flows", type=int, default=6)
    ap.add_argument("--bootstrap-reps", type=int, default=10000)
    ap.add_argument("--out", default="pa_spf_multi_topology_screen")
    args = ap.parse_args()

    if args.topologies < 2 or args.trials_per_topology < 1:
        ap.error("Use at least two topologies and one traffic trial per topology")
    if args.switches < 2 * args.flows:
        ap.error("switches must be at least twice the number of disjoint flows")

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    all_rows = []
    topology_rows = []
    topology_archive = out / "topologies"
    topology_archive.mkdir(parents=True, exist_ok=True)

    for ti in range(args.topologies):
        topo_seed = args.topology_seed + 1_000_003 * ti
        if args.topology_dir:
            snapshot = Path(args.topology_dir) / ("topology_%02d.json" % ti)
            if not snapshot.exists():
                raise FileNotFoundError("Archived topology snapshot not found: %s" % snapshot)
            graph, planes = pa.load_topology_json(snapshot)
            shutil.copyfile(snapshot, topology_archive / snapshot.name)
            attempts = []
        else:
            graph, planes, attempts = base.generate_factorized_graph(
                args.switches, args.degree_per_plane, args.planes, topo_seed
            )
            # Independently confirm the PA module's generator gives exactly the same
            # union and per-plane factors for this seed and NetworkX version.
            graph_pa, planes_pa, _ = pa.generate_factorized_graph(
                args.switches, args.degree_per_plane, args.planes, topo_seed
            )
            if ({pa.norm_edge(u, v) for u, v in graph.edges()} !=
                    {pa.norm_edge(u, v) for u, v in graph_pa.edges()}):
                raise RuntimeError("PFJ generator mismatch in union graph at topology %d" % ti)
            if any({pa.norm_edge(u, v) for u, v in planes[p].edges()} !=
                   {pa.norm_edge(u, v) for u, v in planes_pa[p].edges()}
                   for p in range(args.planes)):
                raise RuntimeError("PFJ generator mismatch in plane factors at topology %d" % ti)
            saved = {
                "nodes": sorted(graph.nodes()),
                "edges": [list(pa.norm_edge(u, v)) for u, v in sorted(graph.edges())],
                "planes": [{"plane": pi, "edges": [list(pa.norm_edge(u, v))
                            for u, v in sorted(plane.edges())]}
                           for pi, plane in enumerate(planes)],
            }
            (topology_archive / ("topology_%02d.json" % ti)).write_text(
                json.dumps(saved, indent=2), encoding="utf-8")
        pa_summary = pa.validate_factorization(graph, planes)
        if graph.number_of_nodes() != args.switches or len(planes) != args.planes:
            raise RuntimeError("Archived topology dimensions do not match requested parameters")

        shortest = base.build_shortest_path_routes(graph, 1, topo_seed + 11)
        ecmp = base.build_shortest_path_routes(graph, args.classes, topo_seed + 23)
        mppr = base.build_mppr_routes(
            graph, planes, args.classes, args.trees_per_plane, topo_seed + 37
        )
        la_routes = adaptive_mppr.build_la_spf_mppr_routes(
            graph, planes, args.classes, args.epsilon, topo_seed + 11
        )

        per_topology = {name: [] for name in ALGORITHMS}
        traffic_rng = random.Random(args.traffic_seed + 104729 * ti)
        for trial in range(args.trials_per_topology):
            nodes = list(graph.nodes())
            traffic_rng.shuffle(nodes)
            flows = [(nodes[2 * i], nodes[2 * i + 1]) for i in range(args.flows)]
            cyclic = [(i + trial) % args.classes for i in range(args.flows)]
            la_classes, _ = adaptive_mppr.select_flow_classes_greedy(
                graph, la_routes, flows, [args.demand_mbps] * args.flows,
                args.capacity_mbps, args.stretch_cap
            )
            pa_assignments, pa_metrics = pa.greedy_assign_paths(
                graph, planes, flows, args.demand_mbps, args.capacity_mbps,
                args.stretch_cap, args.max_paths_per_scope
            )

            policy_data = {
                "shortest": (shortest, [0] * args.flows),
                "ecmp_cyclic": (ecmp, cyclic),
                "original_mppr_cyclic": (mppr, cyclic),
                "la_spf_mppr": (la_routes, la_classes),
            }
            for name, (route_table, selected_classes) in policy_data.items():
                met = adaptive_mppr.evaluate_assignment(
                    graph, route_table, flows, selected_classes,
                    [args.demand_mbps] * args.flows, args.capacity_mbps
                )
                row = {
                    "topology_index": ti,
                    "topology_seed": topo_seed,
                    "trial": trial,
                    "algorithm": name,
                    "flows": ";".join("%d-%d" % x for x in flows),
                    "classes_or_modes": "-".join(map(str, selected_classes)),
                    "max_directed_utilization": met["max_directed_link_utilization"],
                    "over_capacity_links": met["over_capacity_directed_links"],
                    "workload_overloaded": int(met["max_directed_link_utilization"] > 1.0),
                    "sum_squared_utilization": met["sum_squared_directed_utilization"],
                    "total_hops": met["total_hops"],
                    "mean_stretch": met["mean_stretch"],
                }
                all_rows.append(row)
                per_topology[name].append(row)

            pa_row = {
                "topology_index": ti,
                "topology_seed": topo_seed,
                "trial": trial,
                "algorithm": "plane_aware_spf",
                "flows": ";".join("%d-%d" % x for x in flows),
                "classes_or_modes": ";".join(str(x["mode"]) for x in pa_assignments),
                "max_directed_utilization": pa_metrics["max_util"],
                "over_capacity_links": pa_metrics["over_capacity_links"],
                "workload_overloaded": int(pa_metrics["max_util"] > 1.0),
                "sum_squared_utilization": pa_metrics["sum_squared_util"],
                "total_hops": pa_metrics["total_hops"],
                "mean_stretch": pa_metrics["mean_stretch"],
                "plane_assigned_flows": pa_metrics["plane_assigned_flows"],
                "max_selected_flow_stretch": max(float(x["stretch"]) for x in pa_assignments),
                "nonunit_stretch_flows": sum(float(x["stretch"]) > 1.0 + 1e-12 for x in pa_assignments),
                "plane_assigned_flows": pa_metrics["plane_assigned_flows"],
            }
            all_rows.append(pa_row)
            per_topology["plane_aware_spf"].append(pa_row)

        for name in ALGORITHMS:
            rr = per_topology[name]
            topology_rows.append({
                "topology_index": ti,
                "topology_seed": topo_seed,
                "algorithm": name,
                "trials": len(rr),
                "workloads_with_overload_pct": 100.0 * statistics.mean(
                    r["workload_overloaded"] for r in rr
                ),
                "mean_max_directed_utilization": statistics.mean(
                    r["max_directed_utilization"] for r in rr
                ),
                "mean_sum_squared_utilization": statistics.mean(
                    r["sum_squared_utilization"] for r in rr
                ),
                "mean_stretch": statistics.mean(r["mean_stretch"] for r in rr),
                "mean_total_hops": statistics.mean(r["total_hops"] for r in rr),
                "nonunit_stretch_flows": (sum(int(r["nonunit_stretch_flows"]) for r in rr)
                                           if name == "plane_aware_spf" else ""),
                "selected_flow_count": (len(rr) * args.flows if name == "plane_aware_spf" else ""),
                "maximum_selected_flow_stretch": (max(float(r["max_selected_flow_stretch"]) for r in rr)
                                                   if name == "plane_aware_spf" else ""),
                "mean_plane_assigned_flows": (statistics.mean(float(r["plane_assigned_flows"]) for r in rr)
                                               if name == "plane_aware_spf" else ""),
            })
        print("topology %d/%d seed=%d factors=%s edge_conn=%s" % (
            ti + 1, args.topologies, topo_seed, attempts,
            [x["edge_connectivity"] for x in pa_summary["planes"]]
        ))

    write_csv(out / "multi_topology_runs.csv", all_rows)
    write_csv(out / "per_topology_summary.csv", topology_rows)

    aggregate_rows = []
    for name in ALGORITHMS:
        rr = [r for r in all_rows if r["algorithm"] == name]
        aggregate_rows.append({
            "algorithm": name,
            "topologies": args.topologies,
            "total_workloads": len(rr),
            "workloads_with_overload_pct": 100.0 * statistics.mean(
                r["workload_overloaded"] for r in rr
            ),
            "mean_max_directed_utilization": statistics.mean(
                r["max_directed_utilization"] for r in rr
            ),
            "mean_over_capacity_links": statistics.mean(r["over_capacity_links"] for r in rr),
            "mean_sum_squared_utilization": statistics.mean(
                r["sum_squared_utilization"] for r in rr
            ),
            "mean_total_hops": statistics.mean(r["total_hops"] for r in rr),
            "mean_stretch": statistics.mean(r["mean_stretch"] for r in rr),
            "nonunit_stretch_flows": (sum(int(r["nonunit_stretch_flows"]) for r in rr)
                                       if name == "plane_aware_spf" else ""),
            "selected_flow_count": (len(rr) * args.flows if name == "plane_aware_spf" else ""),
            "maximum_selected_flow_stretch": (max(float(r["max_selected_flow_stretch"]) for r in rr)
                                               if name == "plane_aware_spf" else ""),
            "mean_plane_assigned_flows": (statistics.mean(float(r["plane_assigned_flows"]) for r in rr)
                                           if name == "plane_aware_spf" else ""),
        })
    write_csv(out / "aggregate_summary.csv", aggregate_rows)

    # Cluster-paired comparisons: one paired effect per topology, then resample
    # topology clusters. This avoids treating 200 traffic matrices on one graph
    # as 200 independent topology samples.
    paired_rows = []
    for baseline in ALGORITHMS[:-1]:
        per_top_diff_over = []
        per_top_diff_util = []
        per_top_diff_sumsq = []
        for ti in range(args.topologies):
            pa_rr = [r for r in all_rows if r["topology_index"] == ti and r["algorithm"] == "plane_aware_spf"]
            bl_rr = [r for r in all_rows if r["topology_index"] == ti and r["algorithm"] == baseline]
            if len(pa_rr) != len(bl_rr):
                raise AssertionError("Paired workload count mismatch")
            per_top_diff_over.append(statistics.mean(
                a["workload_overloaded"] - b["workload_overloaded"]
                for a, b in zip(pa_rr, bl_rr)
            ))
            per_top_diff_util.append(statistics.mean(
                a["max_directed_utilization"] - b["max_directed_utilization"]
                for a, b in zip(pa_rr, bl_rr)
            ))
            per_top_diff_sumsq.append(statistics.mean(
                a["sum_squared_utilization"] - b["sum_squared_utilization"]
                for a, b in zip(pa_rr, bl_rr)
            ))
        ci_over = bootstrap_cluster_ci(per_top_diff_over, args.traffic_seed + 101, args.bootstrap_reps)
        ci_util = bootstrap_cluster_ci(per_top_diff_util, args.traffic_seed + 211, args.bootstrap_reps)
        ci_sumsq = bootstrap_cluster_ci(per_top_diff_sumsq, args.traffic_seed + 307, args.bootstrap_reps)
        paired_rows.append({
            "comparison": "plane_aware_spf_minus_" + baseline,
            "topology_clusters": args.topologies,
            "trials_per_topology": args.trials_per_topology,
            "mean_overload_incidence_diff_pp": 100.0 * statistics.mean(per_top_diff_over),
            "cluster_bootstrap95_low_pp": 100.0 * ci_over[0],
            "cluster_bootstrap95_high_pp": 100.0 * ci_over[1],
            "mean_max_utilization_diff": statistics.mean(per_top_diff_util),
            "max_util_cluster_bootstrap95_low": ci_util[0],
            "max_util_cluster_bootstrap95_high": ci_util[1],
            "mean_sumsq_diff": statistics.mean(per_top_diff_sumsq),
            "sumsq_cluster_bootstrap95_low": ci_sumsq[0],
            "sumsq_cluster_bootstrap95_high": ci_sumsq[1],
            "topologies_where_PA_has_lower_overload": sum(x < 0 for x in per_top_diff_over),
            "topologies_where_PA_has_higher_overload": sum(x > 0 for x in per_top_diff_over),
        })
    write_csv(out / "paired_effects_cluster_bootstrap.csv", paired_rows)

    manifest = {
        "experiment": "Multi-topology paired graph-level screening of PA-SPF",
        "parameters": vars(args),
        "networkx_version": nx.__version__,
        "topology_generation": ("Loaded exact archived topology JSON snapshots" if args.topology_dir else
                                "Current PFJ sequential rejection generator; each topology independently seeded; connected, spanning, edge-disjoint regular factors."),
        "topology_snapshots": "topologies/topology_XX.json files preserve the exact graph factors used in this run; rerun with --topology-dir topologies to avoid NetworkX generator-version drift.",
        "traffic": "Node-disjoint source-destination pairs; same workload realization used for all algorithms within each topology/trial.",
        "statistics": "Paired effect is computed within each topology; confidence intervals resample topology clusters, not individual traffic matrices.",
        "limitations": [
            "Offline route-load model, not packet-level throughput or latency.",
            "Only the configured graph size, degree, plane count, demand, and traffic model are evaluated.",
            "ECMP baseline is the project's existing cyclic SPF-arborescence approximation, not native OVS SELECT.",
            "Greedy ingress assignment is heuristic, not a global multi-commodity optimum.",
            "The result does not establish fast-failover recovery; that requires the Mininet failure experiment."
        ]
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("\nAggregate summary:")
    for row in aggregate_rows:
        print(row)
    print("\nCluster-paired effects:")
    for row in paired_rows:
        print(row)
    print("Wrote multi-topology screen to", out)


if __name__ == "__main__":
    main()

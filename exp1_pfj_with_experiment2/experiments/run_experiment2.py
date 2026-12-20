#!/usr/bin/env python3
"""Experiment 2: MPPR route quality on RandomFactors PFJ topologies.

For every PFJ plane, this program constructs m nested randomized BFS spanning
reference trees (m in {1,2,4,8} by default), defines
    Phi_m(v,t) = min_{j <= m} d_Tj(v,t),
and routes greedily along a neighbor with strictly smaller potential.

Comparators are exact shortest paths in (i) the selected plane, (ii) the PFJ
union, and (iii) an independently generated conventional RRG. The RRG is a
population/topology reference only; it is not used as a pairwise stretch
denominator because it is a different graph.

The experiment samples source nodes and evaluates each sampled source against
all destinations. Replicate-level summaries are written so that topology
samples, rather than individual source-destination pairs, are the statistical
units in subsequent inference.
"""

from __future__ import annotations

import argparse
import csv
import json
import platform
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import networkx as nx
import numpy as np
import scipy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pfj.graphs import (  # noqa: E402
    generate_conventional_rrg,
    generate_random_disjoint_factor_pfj,
    verify_factorization,
)
from pfj.mppr import (  # noqa: E402
    graph_adjacency,
    path_edges,
    potential_snapshots_from_adjacencies,
    randomized_bfs_tree,
    tree_adjacency,
    route_by_potential,
    stable_priority,
    verify_path_in_plane,
)


def parse_int_list(value: str, name: str) -> list[int]:
    try:
        values = sorted(set(int(item.strip()) for item in value.split(",") if item.strip()))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid {name}: {exc}") from exc
    if not values or any(v <= 0 for v in values):
        raise argparse.ArgumentTypeError(f"{name} must contain positive integers.")
    return values


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="50,100,200,500", help="Comma-separated switch counts.")
    parser.add_argument("--degree", type=int, default=6, help="Total PFJ/RRG degree d.")
    parser.add_argument("--planes", type=int, default=2, help="Number of edge-disjoint PFJ factors K.")
    parser.add_argument("--m-values", default="1,2,4,8", help="Nested BFS-tree counts to evaluate.")
    parser.add_argument("--repeats", type=int, default=20, help="Independent topology samples per N.")
    parser.add_argument("--source-samples", type=int, default=50, help="Uniformly sampled sources per graph.")
    parser.add_argument("--seed", type=int, default=20261217, help="Master seed; follows Experiment 1 seed derivation.")
    parser.add_argument("--max-factor-attempts", type=int, default=100_000, help="Proposal cap per random factor.")
    parser.add_argument("--save-pairs", action="store_true", help="Save each sampled source-destination result (larger CSV).")
    parser.add_argument("--out", default="results/experiment2", help="Output directory.")
    return parser.parse_args()


def derive_seed(master: int, n: int, trial: int, offset: int) -> int:
    """Keep the same seed derivation convention as Experiment 1 v2."""
    return (master + n * 1_000_003 + trial * 10_007 + offset) % (2**32 - 1)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise RuntimeError(f"No rows produced for {path.name}.")
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def mean(values: list[float]) -> float:
    return float(statistics.fmean(values)) if values else float("nan")


def percentile(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    return float(np.percentile(np.asarray(values, dtype=float), p))


def build_reference_trees(
    plane: nx.Graph,
    *,
    m_max: int,
    seed: int,
    plane_id: int,
) -> tuple[list[nx.Graph], list[dict[str, int]]]:
    """Build nested BFS reference trees with distinct sampled roots."""
    n = plane.number_of_nodes()
    if m_max > n:
        raise ValueError(f"m_max={m_max} cannot exceed N={n} when unique roots are used.")
    rng = random.Random(seed)
    roots = list(range(n))
    rng.shuffle(roots)
    trees: list[nx.Graph] = []
    manifest: list[dict[str, int]] = []
    for tree_index in range(m_max):
        root = roots[tree_index]
        tree_seed = stable_priority(seed, plane_id, tree_index, root) % (2**32 - 1)
        tree = randomized_bfs_tree(plane, root=root, seed=tree_seed)
        if tree.number_of_edges() != n - 1 or not nx.is_tree(tree):
            raise AssertionError("Reference tree is not a spanning tree.")
        trees.append(tree)
        manifest.append(
            {
                "plane_id": plane_id,
                "tree_index": tree_index + 1,
                "root": root,
                "tree_seed": int(tree_seed),
            }
        )
    return trees, manifest


def check_route_cross_plane_disjoint(paths: list[list[int]]) -> bool:
    occupied: set[tuple[int, int]] = set()
    for path in paths:
        edges = path_edges(path)
        if occupied & edges:
            return False
        occupied.update(edges)
    return True


def main() -> int:
    args = parse_args()
    try:
        sizes = parse_int_list(args.sizes, "sizes")
        m_values = parse_int_list(args.m_values, "m-values")
    except argparse.ArgumentTypeError as exc:
        raise SystemExit(str(exc)) from exc

    if args.planes < 1 or args.degree % args.planes:
        raise SystemExit("--degree must be divisible by --planes.")
    q = args.degree // args.planes
    if q < 3:
        raise SystemExit("Require q=degree/planes >= 3.")
    if args.repeats < 1 or args.source_samples < 1 or args.max_factor_attempts < 1:
        raise SystemExit("repeats, source-samples, and max-factor-attempts must be positive.")
    m_max = max(m_values)
    for n in sizes:
        if args.degree >= n:
            raise SystemExit(f"N={n} must be greater than degree={args.degree}.")
        if (n * args.degree) % 2 or (n * q) % 2:
            raise SystemExit(f"Invalid handshake parity for N={n}, d={args.degree}, q={q}.")
        if m_max > n:
            raise SystemExit(f"m_max={m_max} cannot exceed N={n}.")

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    per_plane_rows: list[dict[str, Any]] = []
    pair_summary_rows: list[dict[str, Any]] = []
    tree_manifest_rows: list[dict[str, Any]] = []
    sampling_rows: list[dict[str, Any]] = []
    pair_detail_rows: list[dict[str, Any]] = []
    integrity_rows: list[dict[str, Any]] = []

    start_all = time.perf_counter()

    for n in sizes:
        for trial in range(args.repeats):
            print(f"\n[N={n} trial={trial + 1}/{args.repeats}]", flush=True)
            seed_rrg = derive_seed(args.seed, n, trial, 101)
            seed_pfj = derive_seed(args.seed, n, trial, 303)
            seed_sources = derive_seed(args.seed, n, trial, 404)

            print("  generating conventional RRG and random-factor PFJ...", flush=True)
            rrg = generate_conventional_rrg(n, args.degree, seed_rrg)
            pfj_union, planes, sampler_stats = generate_random_disjoint_factor_pfj(
                n=n,
                k=args.planes,
                q=q,
                seed=seed_pfj,
                max_attempts_per_factor=args.max_factor_attempts,
            )
            factor_report = verify_factorization(pfj_union, planes, q)
            if not nx.is_connected(rrg) or not nx.is_connected(pfj_union):
                raise AssertionError("Union graph must be connected.")
            sampling_rows.append(
                {
                    "n": n,
                    "trial": trial,
                    "pfj_seed": seed_pfj,
                    **sampler_stats,
                }
            )

            source_rng = random.Random(seed_sources)
            sources = sorted(source_rng.sample(range(n), min(args.source_samples, n)))

            print(f"  building {m_max} reference BFS trees per plane...", flush=True)
            plane_tree_adjacencies: list[list[list[list[int]]]] = []
            plane_adjacencies: list[list[list[int]]] = []
            for plane_id, plane in enumerate(planes):
                tree_seed = derive_seed(args.seed, n, trial, 50_501 + plane_id * 1_009)
                trees, tree_manifest = build_reference_trees(
                    plane, m_max=m_max, seed=tree_seed, plane_id=plane_id
                )
                plane_tree_adjacencies.append([tree_adjacency(tree) for tree in trees])
                plane_adjacencies.append(graph_adjacency(plane))
                for record in tree_manifest:
                    tree_manifest_rows.append(
                        {"n": n, "trial": trial, "tree_seed_base": tree_seed, **record}
                    )

            # Baseline shortest-path distances are computed once per sampled source.
            baseline: dict[int, dict[str, Any]] = {}
            for source in sources:
                baseline[source] = {
                    "pfj_union": nx.single_source_shortest_path_length(pfj_union, source),
                    "rrg_union": nx.single_source_shortest_path_length(rrg, source),
                    "planes": [
                        nx.single_source_shortest_path_length(plane, source)
                        for plane in planes
                    ],
                }

            # Per-plane accumulators hold all sampled source-destination queries
            # for one graph replicate. Statistical inference later uses each
            # graph replicate as the independent unit.
            plane_acc: dict[tuple[int, int], dict[str, list[float]]] = {
                (m, p): {
                    "route_hops": [],
                    "plane_sp": [],
                    "union_sp": [],
                    "rrg_sp": [],
                    "stretch_plane": [],
                    "stretch_union": [],
                    "initial_potential": [],
                    "hops_over_potential": [],
                }
                for m in m_values
                for p in range(args.planes)
            }
            pair_acc: dict[int, dict[str, list[float]]] = {
                m: {
                    "mean_plane_route": [],
                    "hash_selected_route": [],
                    "best_plane_route": [],
                    "mean_plane_sp": [],
                    "best_plane_sp": [],
                    "union_sp": [],
                    "rrg_sp": [],
                    "hash_selected_stretch_union": [],
                    "best_plane_stretch_union": [],
                    "hash_selected_stretch_plane": [],
                    "edge_disjoint": [],
                }
                for m in m_values
            }
            route_checks = {
                "routes_checked": 0,
                "loop_violations": 0,
                "no_progress_violations": 0,
                "potential_bound_violations": 0,
                "plane_membership_violations": 0,
                "cross_plane_edge_overlap_violations": 0,
            }

            print("  computing potentials and MPPR routes...", flush=True)
            for target in range(n):
                # For this destination, each plane gets nested Phi_m vectors.
                snapshots_by_plane = [
                    potential_snapshots_from_adjacencies(tree_adjs, target, m_values)
                    for tree_adjs in plane_tree_adjacencies
                ]

                for source in sources:
                    if source == target:
                        continue
                    union_sp = int(baseline[source]["pfj_union"][target])
                    rrg_sp = int(baseline[source]["rrg_union"][target])
                    plane_sp_values = [
                        int(baseline[source]["planes"][p][target])
                        for p in range(args.planes)
                    ]

                    for m in m_values:
                        paths_for_planes: list[list[int]] = []
                        route_lengths: list[int] = []
                        initial_potentials: list[int] = []
                        for plane_id in range(args.planes):
                            phi = snapshots_by_plane[plane_id][m]
                            path, initial_phi = route_by_potential(
                                plane_adjacencies[plane_id],
                                phi,
                                source,
                                target,
                                tie_seed=seed_pfj,
                                plane_id=plane_id,
                            )
                            hops = len(path) - 1
                            route_checks["routes_checked"] += 1
                            if not verify_path_in_plane(path, planes[plane_id]):
                                route_checks["plane_membership_violations"] += 1
                                raise AssertionError("MPPR route contains a non-plane edge or repeated node.")
                            if hops > initial_phi:
                                route_checks["potential_bound_violations"] += 1
                                raise AssertionError("MPPR path exceeded its initial potential bound.")
                            if len(set(path)) != len(path):
                                route_checks["loop_violations"] += 1
                                raise AssertionError("MPPR route contains a loop.")
                            if any(phi[v] >= phi[u] for u, v in zip(path[:-1], path[1:])):
                                route_checks["no_progress_violations"] += 1
                                raise AssertionError("MPPR route did not strictly decrease potential.")

                            paths_for_planes.append(path)
                            route_lengths.append(hops)
                            initial_potentials.append(initial_phi)

                            acc = plane_acc[(m, plane_id)]
                            psp = plane_sp_values[plane_id]
                            acc["route_hops"].append(float(hops))
                            acc["plane_sp"].append(float(psp))
                            acc["union_sp"].append(float(union_sp))
                            acc["rrg_sp"].append(float(rrg_sp))
                            acc["stretch_plane"].append(hops / psp if psp else 1.0)
                            acc["stretch_union"].append(hops / union_sp if union_sp else 1.0)
                            acc["initial_potential"].append(float(initial_phi))
                            acc["hops_over_potential"].append(
                                hops / initial_phi if initial_phi else 0.0
                            )

                        disjoint = check_route_cross_plane_disjoint(paths_for_planes)
                        if not disjoint:
                            route_checks["cross_plane_edge_overlap_violations"] += 1
                            raise AssertionError("Routes from different planes share an edge.")

                        selected_plane = stable_priority(
                            seed_sources, source, target, 0x504C414E45
                        ) % args.planes
                        selected_route = route_lengths[selected_plane]
                        selected_plane_sp = plane_sp_values[selected_plane]
                        best_route = min(route_lengths)
                        best_plane_sp = min(plane_sp_values)
                        acc_pair = pair_acc[m]
                        acc_pair["mean_plane_route"].append(mean([float(x) for x in route_lengths]))
                        acc_pair["hash_selected_route"].append(float(selected_route))
                        acc_pair["best_plane_route"].append(float(best_route))
                        acc_pair["mean_plane_sp"].append(mean([float(x) for x in plane_sp_values]))
                        acc_pair["best_plane_sp"].append(float(best_plane_sp))
                        acc_pair["union_sp"].append(float(union_sp))
                        acc_pair["rrg_sp"].append(float(rrg_sp))
                        acc_pair["hash_selected_stretch_union"].append(
                            selected_route / union_sp if union_sp else 1.0
                        )
                        acc_pair["best_plane_stretch_union"].append(
                            best_route / union_sp if union_sp else 1.0
                        )
                        acc_pair["hash_selected_stretch_plane"].append(
                            selected_route / selected_plane_sp if selected_plane_sp else 1.0
                        )
                        acc_pair["edge_disjoint"].append(1.0 if disjoint else 0.0)

                        if args.save_pairs:
                            row: dict[str, Any] = {
                                "n": n,
                                "trial": trial,
                                "m": m,
                                "source": source,
                                "destination": target,
                                "selected_plane_hash": selected_plane,
                                "selected_route_hops": selected_route,
                                "best_plane_route_hops_oracle": best_route,
                                "mean_plane_route_hops": mean(route_lengths),
                                "pfj_union_shortest_hops": union_sp,
                                "rrg_shortest_hops_same_labels_separate_graph": rrg_sp,
                                "paths_edge_disjoint": disjoint,
                            }
                            for plane_id in range(args.planes):
                                row[f"route_hops_plane_{plane_id}"] = route_lengths[plane_id]
                                row[f"shortest_plane_hops_{plane_id}"] = plane_sp_values[plane_id]
                                row[f"initial_potential_plane_{plane_id}"] = initial_potentials[plane_id]
                            pair_detail_rows.append(row)

            for m in m_values:
                for plane_id in range(args.planes):
                    acc = plane_acc[(m, plane_id)]
                    per_plane_rows.append(
                        {
                            "n": n,
                            "trial": trial,
                            "m": m,
                            "plane_id": plane_id,
                            "source_samples": len(sources),
                            "destination_count": n,
                            "pair_queries": len(acc["route_hops"]),
                            "mean_mppr_hops": mean(acc["route_hops"]),
                            "median_mppr_hops": percentile(acc["route_hops"], 50),
                            "p95_mppr_hops": percentile(acc["route_hops"], 95),
                            "max_mppr_hops": max(acc["route_hops"]),
                            "mean_shortest_plane_hops": mean(acc["plane_sp"]),
                            "mean_shortest_pfj_union_hops": mean(acc["union_sp"]),
                            "mean_conventional_rrg_hops": mean(acc["rrg_sp"]),
                            "mean_stretch_vs_plane_shortest": mean(acc["stretch_plane"]),
                            "p95_stretch_vs_plane_shortest": percentile(acc["stretch_plane"], 95),
                            "mean_stretch_vs_pfj_union_shortest": mean(acc["stretch_union"]),
                            "p95_stretch_vs_pfj_union_shortest": percentile(acc["stretch_union"], 95),
                            "mean_initial_potential": mean(acc["initial_potential"]),
                            "mean_hops_over_initial_potential": mean(acc["hops_over_potential"]),
                        }
                    )

                acc_pair = pair_acc[m]
                pair_summary_rows.append(
                    {
                        "n": n,
                        "trial": trial,
                        "m": m,
                        "source_samples": len(sources),
                        "pair_queries": len(acc_pair["hash_selected_route"]),
                        "mean_route_over_planes": mean(acc_pair["mean_plane_route"]),
                        "mean_hash_selected_route_hops": mean(acc_pair["hash_selected_route"]),
                        "p95_hash_selected_route_hops": percentile(acc_pair["hash_selected_route"], 95),
                        "mean_best_plane_route_hops_oracle": mean(acc_pair["best_plane_route"]),
                        "mean_shortest_path_within_plane": mean(acc_pair["mean_plane_sp"]),
                        "mean_best_plane_shortest_path": mean(acc_pair["best_plane_sp"]),
                        "mean_pfj_union_shortest_path": mean(acc_pair["union_sp"]),
                        "mean_conventional_rrg_shortest_path": mean(acc_pair["rrg_sp"]),
                        "mean_hash_selected_stretch_vs_pfj_union": mean(acc_pair["hash_selected_stretch_union"]),
                        "p95_hash_selected_stretch_vs_pfj_union": percentile(acc_pair["hash_selected_stretch_union"], 95),
                        "mean_best_plane_stretch_vs_pfj_union_oracle": mean(acc_pair["best_plane_stretch_union"]),
                        "mean_hash_selected_stretch_vs_selected_plane": mean(acc_pair["hash_selected_stretch_plane"]),
                        "edge_disjoint_route_fraction": mean(acc_pair["edge_disjoint"]),
                    }
                )

            integrity_rows.append(
                {
                    "n": n,
                    "trial": trial,
                    **factor_report,
                    **route_checks,
                    "all_route_checks_passed": all(value == 0 for key, value in route_checks.items() if key != "routes_checked"),
                }
            )
            print(
                f"  completed {route_checks['routes_checked']:,} routes; "
                f"integrity violations=0",
                flush=True,
            )

    elapsed = time.perf_counter() - start_all
    write_csv(out_dir / "per_plane_metrics.csv", per_plane_rows)
    write_csv(out_dir / "pair_summary.csv", pair_summary_rows)
    write_csv(out_dir / "tree_manifest.csv", tree_manifest_rows)
    write_csv(out_dir / "sampling_stats.csv", sampling_rows)
    write_csv(out_dir / "route_integrity.csv", integrity_rows)
    if pair_detail_rows:
        write_csv(out_dir / "pair_details.csv", pair_detail_rows)

    manifest = {
        "experiment": "Experiment 2: Proactive Multi-Plane Potential Routing quality",
        "software": {
            "python": platform.python_version(),
            "networkx": nx.__version__,
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "parameters": {
            "sizes": sizes,
            "total_degree_d": args.degree,
            "planes_K": args.planes,
            "factor_degree_q": q,
            "m_values": m_values,
            "repeats": args.repeats,
            "source_samples": args.source_samples,
            "master_seed": args.seed,
            "max_factor_attempts": args.max_factor_attempts,
        },
        "seed_compatibility": {
            "conventional_rrg_offset": 101,
            "random_factor_pfj_offset": 303,
            "source_sample_offset": 404,
            "note": "RRG and RandomFactors PFJ use the same seed derivation offsets as Experiment 1 v2; exact graph replay requires the same generator and NetworkX versions.",
        },
        "reference_tree_method": "For each plane, generate m_max BFS spanning trees with distinct uniformly shuffled roots and independently randomized neighbor visitation orders. Requested m values use nested prefixes of the same tree sequence.",
        "potential_definition": "Phi_m(v,t) = min_{j=1..m} d_Tj(v,t).",
        "forwarding_rule": "At each node choose a neighbor with strictly smaller potential; among descending neighbors choose minimum potential, with stable flow-specific tie-breaking.",
        "comparators": {
            "plane_shortest_path": "Exact shortest path within the plane containing the MPPR route.",
            "pfj_union_shortest_path": "Exact shortest path in the same PFJ union graph; valid denominator for fabric-level stretch.",
            "conventional_rrg_shortest_path": "Mean shortest-path baseline on a separate conventional RRG sample; reported as a topology-level reference, not a per-pair stretch denominator.",
        },
        "statistical_unit": "Each independently generated graph trial is the replicate. Source-destination pairs within a graph are not treated as independent replicates.",
        "metric_notes": {
            "stretch_vs_plane_shortest": "MPPR route hops divided by exact shortest-path hops in the same plane.",
            "stretch_vs_pfj_union_shortest": "MPPR route hops divided by exact shortest-path hops in the same PFJ union graph.",
            "best_plane_oracle": "Minimum route length across all planes for each pair; an oracle bound, not the hash-selected forwarding policy.",
            "hash_selected_plane": "A deterministic flow-stable hash chooses one plane per source-destination pair, independent of m.",
            "potential_bound": "Every generated route must have hops <= Phi_m(source,destination); checked for every route.",
        },
        "outputs": [
            "per_plane_metrics.csv",
            "pair_summary.csv",
            "tree_manifest.csv",
            "sampling_stats.csv",
            "route_integrity.csv",
            "summary_metrics.csv (created by summarize_experiment2.py)",
            "pair_details.csv (only with --save-pairs)",
        ],
        "elapsed_seconds": elapsed,
        "scope_warning": "This experiment evaluates route quality on generated graphs. It does not measure control-plane message overhead, congestion-aware forwarding, or Mininet data-plane behavior.",
    }
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print("\nExperiment 2 completed.")
    print(f"Per-plane metrics: {out_dir / 'per_plane_metrics.csv'}")
    print(f"Pair summary:     {out_dir / 'pair_summary.csv'}")
    print(f"Integrity checks: {out_dir / 'route_integrity.csv'}")
    print(f"Manifest:         {out_dir / 'run_manifest.json'}")
    print(f"Elapsed:          {elapsed:.1f} seconds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

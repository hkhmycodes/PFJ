#!/usr/bin/env python3
"""Experiment 2B: compare Plane-Locked and Union-Potential MPPR.

This runner reuses the Experiment-2 seed derivation and reference-tree
construction. Run under the same Python/NetworkX versions as Experiment 2 for
exact graph replay (the prior run manifest recorded NetworkX 3.7).

Algorithms compared per sampled source-destination pair:
  1. plane_locked: one route in each factor; this is the original MPPR route
     set and has a structural cross-plane edge-disjointness guarantee.
  2. union_steepest: Union-Potential on the full union, choosing the
     lowest-potential admissible next hop (stable hash for ties).
  3. union_flow_hash: Union-Potential on the full union, choosing among all
     strictly descending next-hops using a stable flow-specific hash.

The graph trial, not an individual pair or flow, is the independent unit for
confidence intervals. This experiment measures graph-level route quality,
not packet-level throughput or controller overhead.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import platform
import random
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Sequence

import networkx as nx
import numpy as np
import scipy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pfj.graphs import generate_random_disjoint_factor_pfj, verify_factorization  # noqa: E402
from pfj.mppr import (  # noqa: E402
    graph_adjacency,
    path_edges,
    potential_snapshots_from_adjacencies,
    randomized_bfs_tree,
    route_by_potential,
    stable_priority,
    tree_adjacency,
    verify_path_in_plane,
)
from pfj.union_potential import (  # noqa: E402
    canonical_edge,
    plane_transition_count,
    route_by_union_potential,
    route_plane_sequence,
    union_potential_from_plane_potentials,
)


ALGOS = ("plane_locked", "union_steepest", "union_flow_hash")


def parse_positive_int_list(value: str, name: str) -> list[int]:
    try:
        result = sorted(set(int(x.strip()) for x in value.split(",") if x.strip()))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid {name}: {exc}") from exc
    if not result or any(x < 1 for x in result):
        raise argparse.ArgumentTypeError(f"{name} must contain positive integers")
    return result


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sizes", default="50,100,200,500")
    p.add_argument("--degree", type=int, default=6)
    p.add_argument("--planes", type=int, default=2)
    p.add_argument("--m-values", default="1,2,4,8")
    p.add_argument("--repeats", type=int, default=20)
    p.add_argument("--source-samples", type=int, default=50)
    p.add_argument("--flows-per-pair", type=int, default=None,
                   help="Number of flow IDs for each union algorithm (default: K).")
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--max-factor-attempts", type=int, default=100000)
    p.add_argument("--save-pairs", action="store_true")
    p.add_argument("--out", default="results/experiment2b")
    p.add_argument("--warn-networkx-version", default="3.7",
                   help="Expected NetworkX version for graph replay; set empty to disable.")
    return p.parse_args()


def derive_seed(master: int, n: int, trial: int, offset: int) -> int:
    # Deliberately identical to Experiment 2.
    return (master + n * 1_000_003 + trial * 10_007 + offset) % (2**32 - 1)


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise RuntimeError(f"No rows produced for {path.name}")
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def mean(xs: Sequence[float]) -> float:
    return float(statistics.fmean(xs)) if xs else math.nan


def percentile(xs: Sequence[float], p: float) -> float:
    return float(np.percentile(np.asarray(xs, dtype=float), p)) if xs else math.nan


def build_reference_trees(
    plane: nx.Graph, *, m_max: int, seed: int, plane_id: int
) -> tuple[list[nx.Graph], list[dict[str, int]]]:
    """Same tree construction and seed sequence as Experiment 2."""
    n = plane.number_of_nodes()
    if m_max > n:
        raise ValueError("m_max cannot exceed N when distinct roots are required")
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
            raise AssertionError("Reference tree is not a spanning tree")
        trees.append(tree)
        manifest.append({"plane_id": plane_id, "tree_index": tree_index + 1,
                         "root": int(root), "tree_seed": int(tree_seed)})
    return trees, manifest


def pairwise_set_metrics(paths: Sequence[Sequence[int]]) -> dict[str, float]:
    """Jaccard overlap and edge-disjoint fraction over pairs of paths."""
    edge_sets = [path_edges(path) for path in paths]
    if len(edge_sets) < 2:
        return {"mean_pairwise_edge_jaccard": math.nan,
                "edge_disjoint_pair_fraction": math.nan}
    jaccards: list[float] = []
    disjoint: list[float] = []
    for i in range(len(edge_sets)):
        for j in range(i + 1, len(edge_sets)):
            inter = len(edge_sets[i] & edge_sets[j])
            union = len(edge_sets[i] | edge_sets[j])
            jaccards.append(inter / union if union else 0.0)
            disjoint.append(1.0 if inter == 0 else 0.0)
    return {"mean_pairwise_edge_jaccard": mean(jaccards),
            "edge_disjoint_pair_fraction": mean(disjoint)}


def route_set_metrics(
    paths: Sequence[Sequence[int]],
    union_dist: int,
    edge_to_plane: dict[tuple[int, int], int],
    initial_potentials: Sequence[int],
    candidate_counts: Sequence[Sequence[int]],
) -> dict[str, float]:
    hops = [len(path) - 1 for path in paths]
    stretches = [h / union_dist for h in hops] if union_dist else [1.0 for _ in hops]
    transitions: list[int] = []
    planes_used: list[int] = []
    crossing_routes: list[float] = []
    for path in paths:
        labels = route_plane_sequence(path, edge_to_plane)
        changes = plane_transition_count(labels)
        used = len(set(labels))
        transitions.append(changes)
        planes_used.append(used)
        crossing_routes.append(1.0 if used > 1 else 0.0)
    overlap = pairwise_set_metrics(paths)
    distinct = len({tuple(path) for path in paths})
    ratios = [h / phi if phi else 0.0 for h, phi in zip(hops, initial_potentials)]
    flat_candidates = [c for row in candidate_counts for c in row]
    return {
        "flow_count": len(paths),
        "mean_route_hops": mean(hops),
        "p95_route_hops": percentile(hops, 95),
        "mean_stretch_vs_union_shortest": mean(stretches),
        "p95_stretch_vs_union_shortest": percentile(stretches, 95),
        "mean_plane_transitions": mean(transitions),
        "p95_plane_transitions": percentile([float(x) for x in transitions], 95),
        "mean_planes_used_per_route": mean([float(x) for x in planes_used]),
        "cross_plane_route_fraction": mean(crossing_routes),
        "mean_descending_candidates_per_hop": mean(flat_candidates),
        "mean_initial_potential": mean([float(x) for x in initial_potentials]),
        "mean_hops_over_initial_potential": mean(ratios),
        "distinct_paths_per_pair": float(distinct),
        "distinct_path_fraction": distinct / len(paths) if paths else math.nan,
        **overlap,
    }


def validate_route(
    path: Sequence[int], potential: Sequence[int], source: int, target: int,
    initial_phi: int, graph: nx.Graph,
) -> dict[str, int]:
    violations = {"loop": 0, "no_progress": 0, "potential_bound": 0,
                  "edge_membership": 0, "destination": 0}
    if len(set(path)) != len(path):
        violations["loop"] += 1
    if not path or path[0] != source or path[-1] != target:
        violations["destination"] += 1
    if any(not graph.has_edge(u, v) for u, v in zip(path[:-1], path[1:])):
        violations["edge_membership"] += 1
    if any(int(potential[v]) >= int(potential[u]) for u, v in zip(path[:-1], path[1:])):
        violations["no_progress"] += 1
    if len(path) - 1 > initial_phi:
        violations["potential_bound"] += 1
    return violations


def main() -> int:
    args = parse_args()
    sizes = parse_positive_int_list(args.sizes, "sizes")
    m_values = parse_positive_int_list(args.m_values, "m-values")
    if args.planes < 1 or args.degree % args.planes:
        raise SystemExit("degree must be divisible by planes")
    q = args.degree // args.planes
    if q < 3:
        raise SystemExit("Require q=degree/planes >= 3")
    if args.repeats < 1 or args.source_samples < 1 or args.max_factor_attempts < 1:
        raise SystemExit("repeats, source-samples and max-factor-attempts must be positive")
    flow_count = args.flows_per_pair if args.flows_per_pair is not None else args.planes
    if flow_count < 2:
        raise SystemExit("flows-per-pair must be at least 2 to measure route overlap")
    m_max = max(m_values)
    for n in sizes:
        if args.degree >= n or (n * args.degree) % 2 or (n * q) % 2:
            raise SystemExit(f"Invalid N/degree parity or degree for N={n}")
        if m_max > n:
            raise SystemExit(f"m_max={m_max} cannot exceed N={n}")

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    pair_rows: list[dict[str, Any]] = []
    pair_details: list[dict[str, Any]] = []
    integrity_rows: list[dict[str, Any]] = []
    tree_rows: list[dict[str, Any]] = []
    sampling_rows: list[dict[str, Any]] = []
    start_all = time.perf_counter()

    for n in sizes:
        for trial in range(args.repeats):
            print(f"\n[N={n} trial={trial + 1}/{args.repeats}]", flush=True)
            seed_pfj = derive_seed(args.seed, n, trial, 303)
            seed_sources = derive_seed(args.seed, n, trial, 404)
            pfj_union, planes, sampler_stats = generate_random_disjoint_factor_pfj(
                n=n, k=args.planes, q=q, seed=seed_pfj,
                max_attempts_per_factor=args.max_factor_attempts,
            )
            factor_report = verify_factorization(pfj_union, planes, q)
            sampling_rows.append({"n": n, "trial": trial, "pfj_seed": seed_pfj, **sampler_stats})
            source_rng = random.Random(seed_sources)
            sources = sorted(source_rng.sample(range(n), min(args.source_samples, n)))

            # Build exactly the same nested reference trees as Experiment 2.
            plane_tree_adjs: list[list[list[list[int]]]] = []
            plane_adjs: list[list[list[int]]] = []
            for plane_id, plane in enumerate(planes):
                tree_seed_base = derive_seed(args.seed, n, trial, 50_501 + plane_id * 1_009)
                trees, manifest = build_reference_trees(
                    plane, m_max=m_max, seed=tree_seed_base, plane_id=plane_id
                )
                plane_tree_adjs.append([tree_adjacency(t) for t in trees])
                plane_adjs.append(graph_adjacency(plane))
                for item in manifest:
                    tree_rows.append({"n": n, "trial": trial,
                                      "tree_seed_base": tree_seed_base, **item})

            union_adj = graph_adjacency(pfj_union)
            edge_to_plane: dict[tuple[int, int], int] = {}
            for plane_id, plane in enumerate(planes):
                for u, v in plane.edges():
                    edge = canonical_edge(int(u), int(v))
                    if edge in edge_to_plane:
                        raise AssertionError(f"Factor overlap found at {edge}")
                    edge_to_plane[edge] = plane_id
            if len(edge_to_plane) != pfj_union.number_of_edges():
                raise AssertionError("Edge-to-plane map does not cover the PFJ union")

            # Pre-compute exact distances once per sampled source.
            union_distances = {
                source: nx.single_source_shortest_path_length(pfj_union, source)
                for source in sources
            }

            for m in m_values:
                # Each target's per-plane potentials and their union minimum.
                algo_pair_values: dict[str, dict[str, list[float]]] = {
                    algo: defaultdict(list) for algo in ALGOS
                }
                # Keep route-level observations to calculate genuine graph-level
                # p95 values (rather than averaging a per-pair p95).
                algo_route_distributions: dict[str, dict[str, list[float]]] = {
                    algo: {"hops": [], "stretch": [], "plane_transitions": []}
                    for algo in ALGOS
                }
                integrity: dict[str, dict[str, int]] = {
                    algo: {"routes_checked": 0, "loop_violations": 0,
                           "no_progress_violations": 0, "potential_bound_violations": 0,
                           "edge_membership_violations": 0, "destination_violations": 0}
                    for algo in ALGOS
                }
                for target in range(n):
                    plane_phi = [
                        potential_snapshots_from_adjacencies(trees, target, [m])[m]
                        for trees in plane_tree_adjs
                    ]
                    phi_union = union_potential_from_plane_potentials(plane_phi)

                    for source in sources:
                        if source == target:
                            continue
                        union_sp = int(union_distances[source][target])

                        # Plane-Locked reference: exactly one route per plane,
                        # using the same Experiment-2 route routine and tie seed.
                        locked_paths: list[list[int]] = []
                        locked_initial: list[int] = []
                        locked_candidates: list[list[int]] = []
                        for plane_id in range(args.planes):
                            path, initial = route_by_potential(
                                plane_adjs[plane_id], plane_phi[plane_id], source, target,
                                tie_seed=seed_pfj, plane_id=plane_id,
                            )
                            check = validate_route(path, plane_phi[plane_id], source,
                                                   target, initial, planes[plane_id])
                            integrity["plane_locked"]["routes_checked"] += 1
                            for key, value in check.items():
                                integrity["plane_locked"][{
                                    "loop": "loop_violations",
                                    "no_progress": "no_progress_violations",
                                    "potential_bound": "potential_bound_violations",
                                    "edge_membership": "edge_membership_violations",
                                    "destination": "destination_violations",
                                }[key]] += value
                            if any(check.values()):
                                raise AssertionError(f"Invalid Plane-Locked route: {check}")
                            locked_paths.append(path)
                            locked_initial.append(initial)
                            locked_candidates.append([])

                        locked_metrics = route_set_metrics(
                            locked_paths, union_sp, edge_to_plane,
                            locked_initial, locked_candidates,
                        )
                        # Old Experiment-2 hash-selected plane metric for direct comparison.
                        selected_plane = stable_priority(
                            seed_sources, source, target, 0x504C414E45
                        ) % args.planes
                        selected_locked_hops = len(locked_paths[selected_plane]) - 1
                        locked_metrics["hash_selected_plane_hops"] = float(selected_locked_hops)
                        locked_metrics["hash_selected_plane_stretch_union"] = (
                            selected_locked_hops / union_sp if union_sp else 1.0
                        )
                        for key, value in locked_metrics.items():
                            if math.isfinite(value):
                                algo_pair_values["plane_locked"][key].append(float(value))
                        for path in locked_paths:
                            hops = len(path) - 1
                            labels = route_plane_sequence(path, edge_to_plane)
                            algo_route_distributions["plane_locked"]["hops"].append(float(hops))
                            algo_route_distributions["plane_locked"]["stretch"].append(
                                hops / union_sp if union_sp else 1.0
                            )
                            algo_route_distributions["plane_locked"]["plane_transitions"].append(
                                float(plane_transition_count(labels))
                            )

                        # Union-Potential policies, with multiple stable flow IDs.
                        for algo, policy in (("union_steepest", "steepest"),
                                             ("union_flow_hash", "flow_hash")):
                            paths: list[list[int]] = []
                            initials: list[int] = []
                            candidate_lists: list[list[int]] = []
                            for flow_id in range(flow_count):
                                result = route_by_union_potential(
                                    union_adj, phi_union, source, target,
                                    tie_seed=seed_pfj, flow_id=flow_id, policy=policy,
                                )
                                path = result.path
                                check = validate_route(path, phi_union, source,
                                                       target, result.initial_potential,
                                                       pfj_union)
                                integrity[algo]["routes_checked"] += 1
                                for key, value in check.items():
                                    integrity[algo][{
                                        "loop": "loop_violations",
                                        "no_progress": "no_progress_violations",
                                        "potential_bound": "potential_bound_violations",
                                        "edge_membership": "edge_membership_violations",
                                        "destination": "destination_violations",
                                    }[key]] += value
                                if any(check.values()):
                                    raise AssertionError(f"Invalid {algo} route: {check}")
                                paths.append(path)
                                initials.append(result.initial_potential)
                                candidate_lists.append(list(result.descending_candidate_counts))

                            metrics = route_set_metrics(
                                paths, union_sp, edge_to_plane, initials, candidate_lists
                            )
                            for path in paths:
                                hops = len(path) - 1
                                labels = route_plane_sequence(path, edge_to_plane)
                                algo_route_distributions[algo]["hops"].append(float(hops))
                                algo_route_distributions[algo]["stretch"].append(
                                    hops / union_sp if union_sp else 1.0
                                )
                                algo_route_distributions[algo]["plane_transitions"].append(
                                    float(plane_transition_count(labels))
                                )
                            for key, value in metrics.items():
                                if math.isfinite(value):
                                    algo_pair_values[algo][key].append(float(value))
                            if args.save_pairs:
                                pair_details.append({
                                    "n": n, "trial": trial, "m": m,
                                    "source": source, "destination": target,
                                    "algorithm": algo, "union_shortest_hops": union_sp,
                                    **metrics,
                                })

                        if args.save_pairs:
                            pair_details.append({
                                "n": n, "trial": trial, "m": m,
                                "source": source, "destination": target,
                                "algorithm": "plane_locked", "union_shortest_hops": union_sp,
                                **locked_metrics,
                            })

                # One row per graph replicate, m, and algorithm. Pair queries
                # are aggregated within each graph before statistical inference.
                for algo in ALGOS:
                    values = algo_pair_values[algo]
                    record: dict[str, Any] = {
                        "n": n, "trial": trial, "m": m, "algorithm": algo,
                        "pair_queries": len(sources) * (n - 1),
                    }
                    for metric, samples in values.items():
                        record[metric] = mean(samples)
                    # These p95 values are computed across all routes in this
                    # graph replicate, not as an average of pair-level maxima.
                    dist = algo_route_distributions[algo]
                    record["p95_route_hops"] = percentile(dist["hops"], 95)
                    record["p95_stretch_vs_union_shortest"] = percentile(dist["stretch"], 95)
                    record["p95_plane_transitions"] = percentile(dist["plane_transitions"], 95)
                    pair_rows.append(record)
                    integrity_rows.append({
                        "n": n, "trial": trial, "m": m, "algorithm": algo,
                        **integrity[algo],
                        "all_checks_passed": all(v == 0 for k, v in integrity[algo].items()
                                                  if k != "routes_checked"),
                    })

                print(f"  m={m}: completed all source-destination pairs", flush=True)

    elapsed = time.perf_counter() - start_all
    write_csv(out_dir / "replicate_metrics.csv", pair_rows)
    write_csv(out_dir / "route_integrity.csv", integrity_rows)
    write_csv(out_dir / "tree_manifest.csv", tree_rows)
    write_csv(out_dir / "sampling_stats.csv", sampling_rows)
    if pair_details:
        write_csv(out_dir / "pair_details.csv", pair_details)

    expected_nx = args.warn_networkx_version.strip()
    manifest = {
        "experiment": "Experiment 2B: Union-Potential MPPR",
        "software": {"python": platform.python_version(), "networkx": nx.__version__,
                      "numpy": np.__version__, "scipy": scipy.__version__},
        "previous_experiment2_networkx": "3.7",
        "exact_topology_replay_version_match": (nx.__version__ == expected_nx) if expected_nx else None,
        "parameters": {"sizes": sizes, "degree_d": args.degree, "planes_K": args.planes,
                       "factor_degree_q": q, "m_values": m_values,
                       "repeats": args.repeats, "source_samples": args.source_samples,
                       "flows_per_pair_union_algorithms": flow_count,
                       "master_seed": args.seed,
                       "max_factor_attempts": args.max_factor_attempts},
        "seed_derivation": {"pfj_offset": 303, "source_offset": 404,
                             "tree_base_offset": 50501, "plane_tree_offset": 1009},
        "union_potential": "Phi_U(v,t)=min_{i=1..K} min_{j=1..m} d_{T_i,j}(v,t)",
        "forwarding_condition": "At every hop choose u in N_G(v) with Phi_U(u,t)<Phi_U(v,t).",
        "policies": {"union_steepest": "minimum-potential descending neighbor, stable hash for ties",
                     "union_flow_hash": "stable flow-specific hash over all strictly descending neighbors",
                     "plane_locked": "one route in each factor, original Experiment-2 plane potential"},
        "metrics": {"stretch": "route_hops / exact shortest-path hops in the same PFJ union",
                    "plane_transitions": "changes in plane label between consecutive path edges",
                    "edge_overlap": "pairwise Jaccard of undirected edge sets among routes for a pair",
                    "statistical_unit": "independent PFJ graph trial; pairs and flow IDs are aggregated within each graph"},
        "outputs": ["replicate_metrics.csv", "summary_metrics.csv", "route_integrity.csv",
                    "tree_manifest.csv", "sampling_stats.csv", "pair_details.csv (optional)"],
        "elapsed_seconds": elapsed,
        "scope_warning": "No control-plane overhead, congestion feedback, packet-level or Mininet performance is measured.",
    }
    (out_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nCompleted Experiment 2B in {elapsed:.1f}s; results: {out_dir}")
    if expected_nx and nx.__version__ != expected_nx:
        print(f"WARNING: NetworkX {nx.__version__} differs from prior run {expected_nx}; "
              "PFJ graph samples may not replay exactly. Comparisons within this run remain paired.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Experiment 2C: efficient, multi-class Union-Potential routing.

The runner compares dynamic Union-Potential policies with proactive
 destination-rooted potential arborescences. For each destination, route classes
 use fixed plane-specific potentials but may traverse any physical edge in the
 PFJ union that strictly decreases the selected potential. A preinstalled
 arborescence reduces forwarding to one next-hop lookup per hop.

The experiment streams destinations, writes checkpointed CSV rows, and reports
potential/index/arborescence construction separately from route generation and
correctness validation.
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
from collections import Counter
from pathlib import Path
from typing import Any, Sequence

import networkx as nx
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pfj.graphs import generate_random_disjoint_factor_pfj, verify_factorization  # noqa: E402
from pfj.mppr import (  # noqa: E402
    graph_adjacency, path_edges, potential_snapshots_from_adjacencies,
    randomized_bfs_tree, stable_priority, tree_adjacency,
)
from pfj.union_potential_fast import (  # noqa: E402
    build_successor_index, route_compiled, route_repulsion_batch,
    route_plane_indexed_repulsion_batch, build_potential_arborescences,
    route_via_arborescence,
)

BASE_ALGORITHMS = (
    "union_steepest", "union_flow_hash", "plane_indexed_union",
    "union_edge_repulsion", "plane_indexed_repulsion",
)


def derive_seed(master: int, n: int, trial: int, offset: int) -> int:
    return (master + n * 1_000_003 + trial * 10_007 + offset) % (2**32 - 1)


def parse_int_list(value: str, name: str) -> list[int]:
    try:
        vals = sorted(set(int(x.strip()) for x in value.split(",") if x.strip()))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid {name}: {exc}") from exc
    if not vals or any(x < 1 for x in vals):
        raise argparse.ArgumentTypeError(f"{name} must contain positive integers")
    return vals


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sizes", default="50,100,200,500")
    p.add_argument("--degree", type=int, default=6)
    p.add_argument("--planes", type=int, default=2)
    p.add_argument("--m-values", default="1,2,4,8")
    p.add_argument("--repeats", type=int, default=20)
    p.add_argument("--source-samples", type=int, default=20)
    p.add_argument("--destination-samples", type=int, default=100,
                   help="0 means all destinations; otherwise uniform sample per graph")
    p.add_argument("--flows-per-pair", type=int, default=2)
    p.add_argument("--edge-penalty", type=float, default=6.0)
    p.add_argument("--arborescence-classes", default="2,4,8",
                   help="Nested route-class counts to compare; e.g. 2,4,8")
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--max-factor-attempts", type=int, default=100000)
    p.add_argument("--progress-every", type=int, default=10)
    p.add_argument("--out", default="results/experiment2c")
    return p.parse_args()


def build_reference_trees(plane: nx.Graph, *, m_max: int, seed: int, plane_id: int) -> tuple[list[list[list[int]]], list[dict[str, int]]]:
    n = plane.number_of_nodes()
    if m_max > n:
        raise ValueError("m_max cannot exceed N")
    rng = random.Random(seed)
    roots = list(range(n))
    rng.shuffle(roots)
    tree_adjs: list[list[list[int]]] = []
    manifest: list[dict[str, int]] = []
    for j in range(m_max):
        root = roots[j]
        tree_seed = stable_priority(seed, plane_id, j, root) % (2**32 - 1)
        tree = randomized_bfs_tree(plane, root=root, seed=tree_seed)
        if tree.number_of_edges() != n - 1 or not nx.is_tree(tree):
            raise AssertionError("Reference tree is not a spanning tree")
        tree_adjs.append(tree_adjacency(tree))
        manifest.append({"tree_index": j + 1, "root": int(root), "tree_seed": int(tree_seed)})
    return tree_adjs, manifest


def write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    keys: list[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(key)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def append_row(path: Path, row: dict[str, Any]) -> None:
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(row))
        if not exists:
            writer.writeheader()
        writer.writerow(row)
        f.flush()


class CSVAppender:
    """Keep a CSV file open; flush at target boundaries for speed and safety."""
    def __init__(self, path: Path):
        self.path = path
        self.file = path.open("w", newline="", encoding="utf-8")
        self.writer = None
        self.fields = None

    def write(self, row: dict[str, Any]) -> None:
        if self.writer is None:
            self.fields = list(row)
            self.writer = csv.DictWriter(self.file, fieldnames=self.fields)
            self.writer.writeheader()
        self.writer.writerow(row)

    def flush(self) -> None:
        self.file.flush()

    def close(self) -> None:
        self.file.flush()
        self.file.close()


def summarize_paths(paths: Sequence[Sequence[int]], union_sp: int,
                    edge_to_plane: dict[tuple[int, int], int]) -> dict[str, float]:
    if not paths:
        return {
            "route_count": 0.0, "mean_hops": math.nan, "p95_hops": math.nan,
            "mean_stretch_union": math.nan, "p95_stretch_union": math.nan,
            "mean_plane_transitions": math.nan, "mean_planes_used": math.nan,
            "distinct_path_fraction": math.nan, "mean_edge_jaccard": math.nan,
            "edge_disjoint_pair_fraction": math.nan,
        }
    hops = [len(p) - 1 for p in paths]
    edge_sets = [path_edges(p) for p in paths]
    jaccards: list[float] = []
    disjoint: list[float] = []
    for i in range(len(edge_sets)):
        for j in range(i + 1, len(edge_sets)):
            inter = len(edge_sets[i] & edge_sets[j])
            uni = len(edge_sets[i] | edge_sets[j])
            jaccards.append(inter / uni if uni else 0.0)
            disjoint.append(float(inter == 0))
    transitions: list[int] = []
    planes_used: list[int] = []
    for path in paths:
        labels = [edge_to_plane[(min(u, v), max(u, v))] for u, v in zip(path[:-1], path[1:])]
        transitions.append(sum(a != b for a, b in zip(labels[:-1], labels[1:])))
        planes_used.append(len(set(labels)))
    return {
        "route_count": len(paths),
        "mean_hops": statistics.fmean(hops) if hops else math.nan,
        "p95_hops": float(np.percentile(hops, 95)) if hops else math.nan,
        "mean_stretch_union": statistics.fmean([h / union_sp for h in hops]) if union_sp else 1.0,
        "p95_stretch_union": float(np.percentile([h / union_sp for h in hops], 95)) if union_sp else 1.0,
        "mean_plane_transitions": statistics.fmean(transitions) if transitions else 0.0,
        "mean_planes_used": statistics.fmean(planes_used) if planes_used else 0.0,
        "distinct_path_fraction": len({tuple(p) for p in paths}) / len(paths) if paths else math.nan,
        "mean_edge_jaccard": statistics.fmean(jaccards) if jaccards else math.nan,
        "edge_disjoint_pair_fraction": statistics.fmean(disjoint) if disjoint else math.nan,
    }


def validate(path: Sequence[int], source: int, target: int,
             potential: Sequence[int], graph: nx.Graph) -> None:
    if not path or path[0] != source or path[-1] != target:
        raise AssertionError("Path endpoint mismatch")
    if len(path) != len(set(path)):
        raise AssertionError("Loop detected")
    if any(not graph.has_edge(u, v) for u, v in zip(path[:-1], path[1:])):
        raise AssertionError("Invalid physical edge")
    if any(int(potential[v]) >= int(potential[u]) for u, v in zip(path[:-1], path[1:])):
        raise AssertionError("Potential did not strictly decrease")
    if len(path) - 1 > int(potential[source]):
        raise AssertionError("Initial-potential bound violated")


def main() -> int:
    args = parse_args()
    sizes = parse_int_list(args.sizes, "sizes")
    m_values = parse_int_list(args.m_values, "m-values")
    arbo_classes = parse_int_list(args.arborescence_classes, "arborescence-classes")
    if any(c < args.planes for c in arbo_classes):
        raise SystemExit("Each arborescence class count must be >= number of planes")
    if 2 not in arbo_classes:
        raise SystemExit("arborescence-classes must include 2 to compare the strict C2 baseline")
    algorithms = BASE_ALGORITHMS + tuple(f"plane_arborescence_c{c}" for c in arbo_classes) + ("plane_arborescence_strict_c2",)
    if args.degree % args.planes:
        raise SystemExit("degree must be divisible by planes")
    q = args.degree // args.planes
    if q < 3:
        raise SystemExit("Require q >= 3")
    if args.flows_per_pair < 2 or args.repeats < 1 or args.source_samples < 1:
        raise SystemExit("flows-per-pair >= 2, repeats >= 1 and source-samples >= 1 required")
    if args.flows_per_pair < max(arbo_classes):
        print(
            f"WARNING: flows-per-pair={args.flows_per_pair} is below the largest arborescence class count "
            f"({max(arbo_classes)}); some classes will not be exercised for each source-destination pair. "
            "Use flows-per-pair >= max(arborescence-classes) for a full route-class comparison.",
            flush=True,
        )
    if args.destination_samples < 0 or args.progress_every < 1:
        raise SystemExit("destination-samples must be >=0 and progress-every >=1")

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)
    metrics_path = out / "target_metrics.csv"
    integrity_path = out / "route_integrity.csv"
    timing_path = out / "timing_metrics.csv"
    sampling_path = out / "sampling_stats.csv"
    arb_path = out / "arborescence_diagnostics.csv"
    # Start clean to avoid silently mixing different runs.
    for pth in (metrics_path, integrity_path, timing_path, sampling_path, arb_path, out / "tree_manifest.csv"):
        if pth.exists():
            raise SystemExit(f"Output file already exists: {pth}. Choose a new --out directory.")
    metrics_csv = CSVAppender(metrics_path)
    integrity_csv = CSVAppender(integrity_path)
    timing_csv = CSVAppender(timing_path)
    sampling_csv = CSVAppender(sampling_path)
    arb_csv = CSVAppender(arb_path)

    start_all = time.perf_counter()
    total_targets = 0
    for n in sizes:
        for trial in range(args.repeats):
            print(f"\n[N={n} trial={trial + 1}/{args.repeats}] generating PFJ...", flush=True)
            seed_pfj = derive_seed(args.seed, n, trial, 303)
            seed_sources = derive_seed(args.seed, n, trial, 404)
            seed_targets = derive_seed(args.seed, n, trial, 405)
            pfj, planes, sampler_stats = generate_random_disjoint_factor_pfj(
                n=n, k=args.planes, q=q, seed=seed_pfj,
                max_attempts_per_factor=args.max_factor_attempts,
            )
            verify_factorization(pfj, planes, q)
            source_rng = random.Random(seed_sources)
            sources = sorted(source_rng.sample(range(n), min(args.source_samples, n)))
            destination_count = n if args.destination_samples == 0 else min(args.destination_samples, n)
            target_rng = random.Random(seed_targets)
            targets = sorted(target_rng.sample(range(n), destination_count))
            sampling_csv.write({"n": n, "trial": trial, "pfj_seed": seed_pfj, **sampler_stats})

            plane_tree_adjs: list[list[list[list[int]]]] = []
            tree_manifest: list[dict[str, Any]] = []
            for plane_id, plane in enumerate(planes):
                tree_seed = derive_seed(args.seed, n, trial, 50501 + plane_id * 1009)
                tree_adjs, manifest = build_reference_trees(plane, m_max=max(m_values), seed=tree_seed, plane_id=plane_id)
                plane_tree_adjs.append(tree_adjs)
                for row in manifest:
                    tree_manifest.append({"n": n, "trial": trial, "plane": plane_id, **row})
            manifest_path = out / "tree_manifest.csv"
            if tree_manifest:
                if not manifest_path.exists():
                    write_rows(manifest_path, tree_manifest)
                else:
                    with manifest_path.open("a", newline="", encoding="utf-8") as mf:
                        writer = csv.DictWriter(mf, fieldnames=list(tree_manifest[0]))
                        writer.writerows(tree_manifest)

            union_adj = graph_adjacency(pfj)
            plane_adjs = [graph_adjacency(p) for p in planes]
            edge_to_plane: dict[tuple[int, int], int] = {}
            for pid, plane in enumerate(planes):
                for u, v in plane.edges():
                    edge_to_plane[(min(u, v), max(u, v))] = pid

            # One exact BFS per sampled source; reused for every destination/m.
            t0 = time.perf_counter()
            union_dist = {s: nx.single_source_shortest_path_length(pfj, s) for s in sources}
            shortest_time = time.perf_counter() - t0

            for ti, target in enumerate(targets, start=1):
                t_pot = time.perf_counter()
                snapshots_by_plane = [
                    potential_snapshots_from_adjacencies(tree_adjs, target, m_values)
                    for tree_adjs in plane_tree_adjs
                ]
                potential_time = time.perf_counter() - t_pot
                # Record shared work exactly once per target. It is not charged
                # repeatedly to every routing policy.
                timing_csv.write({
                    "n": n, "trial": trial, "target": target, "m": 0,
                    "algorithm": "shared_potential_precompute",
                    "potential_precompute_seconds": potential_time,
                    "successor_index_build_seconds": 0.0,
                    "arborescence_build_seconds": 0.0,
                    "strict_arborescence_build_seconds": 0.0,
                    "route_generation_seconds": 0.0,
                    "validation_seconds": 0.0,
                })
                for m in m_values:
                    plane_phi_np = [np.asarray(snapshots[m], dtype=np.int32)
                                    for snapshots in snapshots_by_plane]
                    phi_union = np.minimum.reduce(plane_phi_np)
                    t_idx = time.perf_counter()
                    index = build_successor_index(union_adj, phi_union)
                    plane_indexes = [build_successor_index(union_adj, pphi) for pphi in plane_phi_np]
                    index_time = time.perf_counter() - t_idx
                    t_arb = time.perf_counter()
                    arbs = build_potential_arborescences(
                        union_adj, plane_phi_np, target, tie_seed=seed_pfj,
                        edge_penalty=args.edge_penalty, class_count=max(arbo_classes),
                    )
                    arborescence_time = time.perf_counter() - t_arb
                    t_strict_arb = time.perf_counter()
                    strict_arbs = build_potential_arborescences(
                        union_adj, plane_phi_np, target, tie_seed=seed_pfj,
                        strict_avoid_used=True, class_count=2,
                    )
                    strict_arborescence_time = time.perf_counter() - t_strict_arb
                    for policy_name, tree_set in ((f"soft_penalty_c{len(arbs)}", arbs), ("strict_avoid_used_c2", strict_arbs)):
                        for tree in tree_set:
                            arb_csv.write({
                                "n": n, "trial": trial, "target": target, "m": m,
                                "policy": policy_name, "route_class": tree.route_class,
                                "plane": tree.plane_id,
                                "selected_edges": len(tree.selected_edges),
                                "reused_edges_vs_previous_planes": len(tree.reused_edges),
                                "reused_edge_fraction": len(tree.reused_edges) / max(1, len(tree.selected_edges)),
                                "fallback_nodes": tree.fallback_nodes,
                                "edge_disjoint_from_previous_planes": not bool(tree.reused_edges),
                            })
                    timing_csv.write({
                        "n": n, "trial": trial, "target": target, "m": m,
                        "algorithm": "shared_index_and_arborescence_build",
                        "potential_precompute_seconds": 0.0,
                        "successor_index_build_seconds": index_time,
                        "arborescence_build_seconds": arborescence_time,
                        "strict_arborescence_build_seconds": strict_arborescence_time,
                        "route_generation_seconds": 0.0,
                        "validation_seconds": 0.0,
                    })

                    # Aggregate pair-level metrics for this target. Stretch is
                    # computed with each pair's exact union shortest path.
                    pair_summaries: dict[str, list[dict[str, float]]] = {a: [] for a in algorithms}
                    all_route_hops: dict[str, list[float]] = {a: [] for a in algorithms}
                    all_route_stretches: dict[str, list[float]] = {a: [] for a in algorithms}
                    route_seconds = {a: 0.0 for a in algorithms}
                    validation_seconds = {a: 0.0 for a in algorithms}
                    route_counts = {a: 0 for a in algorithms}
                    for source in sources:
                        if source == target:
                            continue
                        sp = int(union_dist[source][target])
                        paths_by_algo: dict[str, list[list[int]]] = {a: [] for a in algorithms}
                        validation_potentials: dict[str, list[Sequence[int]]] = {a: [] for a in algorithms}

                        # Global Union-Potential baselines.
                        t_route = time.perf_counter()
                        for flow_id in range(args.flows_per_pair):
                            r = route_compiled(
                                index, phi_union, source, target,
                                tie_seed=seed_pfj, flow_id=flow_id, policy="steepest",
                            )
                            paths_by_algo["union_steepest"].append(list(r.path))
                            validation_potentials["union_steepest"].append(phi_union)
                        route_seconds["union_steepest"] += time.perf_counter() - t_route

                        t_route = time.perf_counter()
                        for flow_id in range(args.flows_per_pair):
                            r = route_compiled(
                                index, phi_union, source, target,
                                tie_seed=seed_pfj, flow_id=flow_id, policy="flow_hash",
                            )
                            paths_by_algo["union_flow_hash"].append(list(r.path))
                            validation_potentials["union_flow_hash"].append(phi_union)
                        route_seconds["union_flow_hash"] += time.perf_counter() - t_route

                        # Fixed plane-specific potential per flow, but any physical
                        # union edge is allowed if it strictly decreases that potential.
                        t_route = time.perf_counter()
                        for flow_id in range(args.flows_per_pair):
                            pid = flow_id % args.planes
                            r = route_compiled(
                                plane_indexes[pid], plane_phi_np[pid], source, target,
                                tie_seed=seed_pfj, flow_id=flow_id, policy="flow_hash",
                            )
                            paths_by_algo["plane_indexed_union"].append(list(r.path))
                            validation_potentials["plane_indexed_union"].append(plane_phi_np[pid])
                        route_seconds["plane_indexed_union"] += time.perf_counter() - t_route

                        # Proactive forwarding classes: each class is a fixed
                        # destination-rooted arborescence; each hop is a next-hop
                        # lookup. Larger class counts offer more alternatives but
                        # increase per-destination FIB construction and local state.
                        for class_count in arbo_classes:
                            algo = f"plane_arborescence_c{class_count}"
                            t_route = time.perf_counter()
                            for flow_id in range(args.flows_per_pair):
                                route_class = flow_id % class_count
                                arb = arbs[route_class]
                                path = route_via_arborescence(arb, source)
                                paths_by_algo[algo].append(list(path))
                                validation_potentials[algo].append(plane_phi_np[arb.plane_id])
                            route_seconds[algo] += time.perf_counter() - t_route

                        algo = "plane_arborescence_strict_c2"
                        t_route = time.perf_counter()
                        for flow_id in range(args.flows_per_pair):
                            arb = strict_arbs[flow_id % 2]
                            path = route_via_arborescence(arb, source)
                            paths_by_algo[algo].append(list(path))
                            validation_potentials[algo].append(plane_phi_np[arb.plane_id])
                        route_seconds[algo] += time.perf_counter() - t_route

                        t_route = time.perf_counter()
                        mixed_repelled = route_plane_indexed_repulsion_batch(
                            plane_indexes, plane_phi_np, source, target,
                            tie_seed=seed_pfj, flow_count=args.flows_per_pair,
                            penalty=args.edge_penalty,
                        )
                        for flow_id, r in enumerate(mixed_repelled):
                            pid = flow_id % args.planes
                            paths_by_algo["plane_indexed_repulsion"].append(list(r.path))
                            validation_potentials["plane_indexed_repulsion"].append(plane_phi_np[pid])
                        route_seconds["plane_indexed_repulsion"] += time.perf_counter() - t_route

                        t_route = time.perf_counter()
                        repelled = route_repulsion_batch(
                            index, phi_union, source, target,
                            tie_seed=seed_pfj, flow_count=args.flows_per_pair,
                            penalty=args.edge_penalty,
                        )
                        for r in repelled:
                            paths_by_algo["union_edge_repulsion"].append(list(r.path))
                            validation_potentials["union_edge_repulsion"].append(phi_union)
                        route_seconds["union_edge_repulsion"] += time.perf_counter() - t_route

                        # Validation is deliberately timed separately from route
                        # generation, so timing results measure algorithm work rather
                        # than correctness-check overhead.
                        for algo in algorithms:
                            t_val = time.perf_counter()
                            for path, potential in zip(paths_by_algo[algo], validation_potentials[algo]):
                                validate(path, source, target, potential, pfj)
                                route_counts[algo] += 1
                            validation_seconds[algo] += time.perf_counter() - t_val
                            pair_metric = summarize_paths(paths_by_algo[algo], sp, edge_to_plane)
                            pair_summaries[algo].append(pair_metric)
                            all_route_hops[algo].extend(float(len(path) - 1) for path in paths_by_algo[algo])
                            all_route_stretches[algo].extend(
                                float((len(path) - 1) / sp) if sp else 1.0
                                for path in paths_by_algo[algo]
                            )

                    for algo in algorithms:
                        pair_values = pair_summaries[algo]
                        metric_names = list(pair_values[0]) if pair_values else []
                        row: dict[str, Any] = {
                            "n": n, "trial": trial, "target": target, "m": m,
                            "algorithm": algo,
                            "source_count": len([s for s in sources if s != target]),
                            "route_count": route_counts[algo],
                            "route_generation_seconds": route_seconds[algo],
                            "validation_seconds": validation_seconds[algo],
                        }
                        for metric in metric_names:
                            vals = [r[metric] for r in pair_values if math.isfinite(r[metric])]
                            row[metric] = statistics.fmean(vals) if vals else math.nan
                        row["p95_route_hops"] = float(np.percentile(all_route_hops[algo], 95)) if all_route_hops[algo] else math.nan
                        row["p95_stretch_union"] = float(np.percentile(all_route_stretches[algo], 95)) if all_route_stretches[algo] else math.nan
                        metrics_csv.write(row)
                        integrity_csv.write({
                            "n": n, "trial": trial, "target": target, "m": m,
                            "algorithm": algo, "routes_checked": route_counts[algo],
                            "violations": 0, "all_passed": True,
                        })
                        timing_csv.write({
                            "n": n, "trial": trial, "target": target, "m": m,
                            "algorithm": algo,
                            "potential_precompute_seconds": 0.0,
                            "successor_index_build_seconds": 0.0,
                            "arborescence_build_seconds": 0.0,
                            "strict_arborescence_build_seconds": 0.0,
                            "route_generation_seconds": route_seconds[algo],
                            "validation_seconds": validation_seconds[algo],
                        })

                # Flush only once per completed destination rather than reopening
                # CSV files for every row (important for large Windows runs).
                metrics_csv.flush()
                integrity_csv.flush()
                timing_csv.flush()
                sampling_csv.flush()
                arb_csv.flush()
                total_targets += 1
                if ti % args.progress_every == 0 or ti == len(targets):
                    print(f"  destinations {ti}/{len(targets)} completed; latest target={target}", flush=True)
                (out / "checkpoint.json").write_text(json.dumps({
                    "status": "running", "n": n, "trial": trial,
                    "last_completed_target": target, "targets_completed_in_trial": ti,
                    "total_targets_completed": total_targets,
                }, indent=2), encoding="utf-8")

    metrics_csv.close()
    integrity_csv.close()
    timing_csv.close()
    sampling_csv.close()
    arb_csv.close()
    elapsed = time.perf_counter() - start_all
    manifest = {
        "experiment": "Experiment 2C: Optimized Union-Potential and Edge-Repulsion",
        "software": {"python": platform.python_version(), "networkx": nx.__version__, "numpy": np.__version__},
        "parameters": vars(args),
        "algorithm_set": list(algorithms),
        "arborescence_classes": arbo_classes,
        "algorithms": {
            "union_steepest": "Compiled minimum-potential descending successors; one hash per hop.",
            "union_flow_hash": "Compiled all-descending successor lists; one hash per hop.",
            "plane_indexed_union": "Each flow uses one fixed plane-specific potential but may forward over any union edge that strictly decreases it; flow ID selects the plane potential.",
            "plane_arborescence_cC": "C nested destination-rooted next-hop arborescences are precomputed on the full union; route class c uses plane-specific potential c mod K and later trees use a soft edge-reuse penalty; every FIB hop is a table lookup.",
            "plane_arborescence_strict_c2": "Two destination-rooted arborescences; an unused descending edge is preferred whenever available, otherwise the least-used admissible edge is used. This is not a global edge-disjointness guarantee unless the local availability condition holds at every node.",
            "plane_indexed_repulsion": "Each flow uses a fixed plane-specific potential over the full union, while a shared per-pair edge-use counter discourages reusing edges selected by earlier flows.",
            "union_edge_repulsion": "Sequential per-pair routing with additive penalty on previously used undirected edges; every hop remains strictly descending.",
        },
        "complexity_notes": {
            "potential_computation": "O(K*m*N) per destination using tree traversals; all requested m snapshots are built in one nested pass.",
            "successor_index_build": "O(K*E) per destination and m (one union index plus K plane-potential indexes); indexes are reused across sampled sources and flows.",
            "arborescence_build": "O(C*E) per destination and m for C route classes; each non-target node scans union neighbors once per class.",
            "route_execution": "O(L) for compiled policies and preinstalled arborescences, where L is route length; edge-repulsion adds O(L*d) local scoring.",
            "memory": "O(K*m*N + K*E) per active destination, plus O(N) source-distance maps; destinations are streamed rather than cached together.",
            "fib_state": "C preinstalled arborescences store one local next-hop per (destination, route-class, switch): O(C*R) entries per switch for R destination prefixes, excluding labels and metadata.",
        },
        "scope_warning": "This experiment measures algorithmic route quality and software execution time. It does not measure packet-level throughput, congestion feedback, hardware forwarding speed, or Mininet performance.",
        "elapsed_seconds": elapsed,
    }
    (out / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out / "checkpoint.json").write_text(json.dumps({"status": "completed", "elapsed_seconds": elapsed}, indent=2), encoding="utf-8")
    print(f"\nExperiment 2C completed in {elapsed:.2f}s. Results: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

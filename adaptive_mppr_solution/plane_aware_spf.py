#!/usr/bin/env python3
"""Plane-Aware SPF core for PFJ.

The module is deliberately independent of Mininet/OVS so that route selection,
plane confinement, path stretch, and single-link failover invariants can be
validated before packet-level emulation.

Algorithm:
  * enumerate equal-cost shortest paths in each PFJ plane;
  * also retain union-graph shortest paths as a stretch-safe fallback;
  * greedily assign each flow to a candidate route using projected directed
    link load, then stretch/hops and deterministic tie-breaking;
  * on a primary-link failure, change to a flow/failure-specific backup label
    and follow an SPF route in a different plane.

A backup label is terminal: it uses only static SPF forwarding in the chosen
plane and cannot trigger another plane transition. This gives a two-phase
loop-freedom argument in the expanded (switch, label) state space.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

import networkx as nx

Node = int
Edge = Tuple[int, int]
Mode = Union[int, str]  # plane index or "union"


def norm_edge(u: int, v: int) -> Edge:
    return (u, v) if u < v else (v, u)


def stable_int(*parts: object) -> int:
    payload = "|".join(str(x) for x in parts).encode("utf-8")
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")


def generate_factorized_graph(
    n: int, q: int, k: int, seed: int, max_attempts_per_plane: int = 100_000
) -> Tuple[nx.Graph, List[nx.Graph], List[int]]:
    """Use the same sequential-rejection PFJ generator as the current project."""
    if n <= q or (n * q) % 2:
        raise ValueError("n must be > q and n*q must be even")
    if k < 2 or q < 1:
        raise ValueError("PA-SPF-PFF requires at least two planes and q>=1")

    used_edges = set()
    planes: List[nx.Graph] = []
    attempts_used: List[int] = []
    for plane_idx in range(k):
        accepted = None
        for attempt in range(1, max_attempts_per_plane + 1):
            trial_seed = seed + plane_idx * 10_000_019 + attempt * 104_729
            candidate = nx.random_regular_graph(q, n, seed=trial_seed)
            if not nx.is_connected(candidate):
                continue
            candidate_edges = {norm_edge(u, v) for u, v in candidate.edges()}
            if candidate_edges & used_edges:
                continue
            accepted = candidate
            attempts_used.append(attempt)
            used_edges.update(candidate_edges)
            break
        if accepted is None:
            raise RuntimeError("Could not generate connected edge-disjoint PFJ factors")
        planes.append(accepted)

    graph = nx.Graph()
    graph.add_nodes_from(range(n))
    for plane in planes:
        graph.add_edges_from(plane.edges())
    if not nx.is_connected(graph):
        raise AssertionError("PFJ union is unexpectedly disconnected")
    if any(not nx.is_connected(p) for p in planes):
        raise AssertionError("A PFJ plane is disconnected")
    return graph, planes, attempts_used


def load_topology_json(path: Path) -> Tuple[nx.Graph, List[nx.Graph]]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    graph = nx.Graph()
    graph.add_nodes_from(doc["nodes"])
    graph.add_edges_from(tuple(e) for e in doc["edges"])
    planes = []
    for entry in doc["planes"]:
        plane = nx.Graph()
        plane.add_nodes_from(doc["nodes"])
        plane.add_edges_from(tuple(e) for e in entry["edges"])
        planes.append(plane)
    validate_factorization(graph, planes)
    return graph, planes


def validate_factorization(graph: nx.Graph, planes: Sequence[nx.Graph]) -> Dict[str, object]:
    if len(planes) < 2:
        raise ValueError("At least two planes are required")
    node_set = set(graph.nodes())
    edge_owner: Dict[Edge, int] = {}
    per_plane = []
    for p_idx, plane in enumerate(planes):
        if set(plane.nodes()) != node_set:
            raise AssertionError("Every plane must span the same switch set")
        if not nx.is_connected(plane):
            raise AssertionError("Every plane must be connected")
        for u, v in plane.edges():
            edge = norm_edge(u, v)
            if edge in edge_owner:
                raise AssertionError("PFJ plane edge sets overlap")
            edge_owner[edge] = p_idx
        degrees = {d for _, d in plane.degree()}
        if len(degrees) != 1:
            raise AssertionError("Each PFJ plane must be regular")
        per_plane.append({
            "plane": p_idx,
            "edges": plane.number_of_edges(),
            "degree": next(iter(degrees)),
            "edge_connectivity": nx.edge_connectivity(plane),
            "diameter": nx.diameter(plane),
        })
    graph_edges = {norm_edge(u, v) for u, v in graph.edges()}
    if graph_edges != set(edge_owner):
        raise AssertionError("Planes do not exactly factor the union edge set")
    union_degrees = {d for _, d in graph.degree()}
    if len(union_degrees) != 1:
        raise AssertionError("PFJ union is not regular")
    return {
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "union_degree": next(iter(union_degrees)),
        "planes": per_plane,
    }


def edge_plane_map(planes: Sequence[nx.Graph]) -> Dict[Edge, int]:
    owner: Dict[Edge, int] = {}
    for p, plane in enumerate(planes):
        for u, v in plane.edges():
            e = norm_edge(u, v)
            if e in owner:
                raise AssertionError("Overlapping plane edge sets")
            owner[e] = p
    return owner


def build_spf_next_hops(graph: nx.Graph, seed: int, scope: str) -> Dict[Node, Dict[Node, Node]]:
    """Build deterministic destination-rooted SPF arborescences.

    For every forwarding step v->u, d_t(u)=d_t(v)-1. The tie-break is stable
    across runs and does not depend on Python's randomized hash().
    """
    routes: Dict[Node, Dict[Node, Node]] = {}
    nodes = sorted(graph.nodes())
    for dest in nodes:
        distances = dict(nx.single_source_shortest_path_length(graph, dest))
        nxt: Dict[Node, Node] = {}
        for v in nodes:
            if v == dest:
                continue
            choices = [u for u in graph.neighbors(v) if distances[u] == distances[v] - 1]
            if not choices:
                raise AssertionError("Connected SPF graph has no descending neighbor")
            choices.sort(key=lambda u: stable_int(seed, scope, dest, v, u))
            nxt[v] = choices[0]
        routes[dest] = nxt
    return routes


def extract_path_from_next_hops(
    next_hops_by_dest: Mapping[Node, Mapping[Node, Node]], source: Node, dest: Node
) -> List[Node]:
    if source == dest:
        return [source]
    nxt = next_hops_by_dest[dest]
    path = [source]
    seen = {source}
    while path[-1] != dest:
        u = nxt[path[-1]]
        if u in seen:
            raise AssertionError("SPF next-hop table contains a cycle")
        path.append(u)
        seen.add(u)
        if len(path) > len(nxt) + 1:
            raise AssertionError("SPF path exceeds simple-path limit")
    return path


def enumerate_shortest_paths(
    graph: nx.Graph, source: Node, dest: Node, limit: int = 64
) -> List[List[Node]]:
    """Enumerate the first `limit` shortest paths in deterministic lexicographic order.

    We traverse the shortest-path DAG using sorted neighbours. This avoids the
    version/adjacency-order sensitivity that can occur when truncating
    NetworkX all_shortest_paths() before sorting the returned paths.
    """
    if limit < 1:
        raise ValueError("limit must be positive")
    if source == dest:
        return [[source]]
    dist_s = dict(nx.single_source_shortest_path_length(graph, source))
    if dest not in dist_s:
        raise nx.NetworkXNoPath("No path between %s and %s" % (source, dest))
    dist_t = dict(nx.single_source_shortest_path_length(graph, dest))
    shortest = dist_s[dest]
    paths: List[List[Node]] = []
    stack: List[Tuple[Node, List[Node]]] = [(source, [source])]
    while stack and len(paths) < limit:
        node, prefix = stack.pop()
        if node == dest:
            paths.append(prefix)
            continue
        next_nodes = [u for u in graph.neighbors(node)
                      if dist_s.get(u) == dist_s[node] + 1
                      and dist_s[u] + dist_t.get(u, shortest + 1) == shortest]
        # Reverse push order so the lexicographically smallest branch is popped first.
        for u in sorted(next_nodes, reverse=True):
            stack.append((u, prefix + [u]))
    if not paths:
        raise nx.NetworkXNoPath("No shortest path between %s and %s" % (source, dest))
    return paths


def build_candidate_paths(
    graph: nx.Graph,
    planes: Sequence[nx.Graph],
    source: Node,
    dest: Node,
    stretch_cap: float = 1.25,
    max_paths_per_scope: int = 64,
) -> List[dict]:
    """Candidate set = all admissible per-plane SPF paths + union SPF paths.

    Union shortest paths are always present as a stretch-1 fallback. Plane paths
    are admitted only when their hop stretch to the union SPF distance is <= cap.
    Exact duplicate node sequences are de-duplicated, retaining the plane label
    when a route is wholly contained in a single plane.
    """
    union_hops = nx.shortest_path_length(graph, source, dest)
    raw: List[dict] = []
    for p_idx, plane in enumerate(planes):
        plane_hops = nx.shortest_path_length(plane, source, dest)
        stretch = float(plane_hops) / float(union_hops)
        if stretch <= stretch_cap + 1e-12:
            for path in enumerate_shortest_paths(plane, source, dest, max_paths_per_scope):
                raw.append({"mode": p_idx, "plane": p_idx, "path": path,
                            "hops": len(path) - 1, "stretch": stretch})
    for path in enumerate_shortest_paths(graph, source, dest, max_paths_per_scope):
        raw.append({"mode": "union", "plane": "", "path": path,
                    "hops": len(path) - 1, "stretch": 1.0})

    dedup: Dict[Tuple[Node, ...], dict] = {}
    for row in raw:
        key = tuple(row["path"])
        priority = 0 if row["mode"] != "union" else 1
        old = dedup.get(key)
        if old is None or priority < old["_priority"]:
            copy = dict(row)
            copy["_priority"] = priority
            dedup[key] = copy
    candidates = list(dedup.values())
    for row in candidates:
        row.pop("_priority", None)
    candidates.sort(key=lambda r: (
        r["hops"], r["stretch"], 1 if r["mode"] == "union" else 0,
        str(r["mode"]), tuple(r["path"])
    ))
    return candidates


def path_load_metrics(load: Mapping[Edge, float], capacity_mbps: float) -> Tuple[float, float, int]:
    utils = [value / capacity_mbps for value in load.values()]
    return (max(utils, default=0.0), sum(x * x for x in utils), sum(x > 1.0 for x in utils))


def greedy_assign_paths(
    graph: nx.Graph,
    planes: Sequence[nx.Graph],
    flows: Sequence[Tuple[Node, Node]],
    demand_mbps: float = 90.0,
    capacity_mbps: float = 100.0,
    stretch_cap: float = 1.25,
    max_paths_per_scope: int = 64,
) -> Tuple[List[dict], dict]:
    """Greedy joint route assignment using all equal-cost shortest alternatives."""
    if not flows:
        return [], {"max_util": 0.0, "sum_squared_util": 0.0, "over_capacity_links": 0}
    if demand_mbps < 0 or capacity_mbps <= 0:
        raise ValueError("Invalid traffic demand/capacity")
    options = [build_candidate_paths(graph, planes, s, t, stretch_cap, max_paths_per_scope)
               for s, t in flows]
    order = sorted(range(len(flows)), key=lambda i: (
        len(options[i]), -demand_mbps,
        -nx.shortest_path_length(graph, flows[i][0], flows[i][1]),
        flows[i][0], flows[i][1]
    ))
    load: Dict[Edge, float] = defaultdict(float)
    assignments: List[Optional[dict]] = [None] * len(flows)
    for flow_idx in order:
        best = None
        for candidate in options[flow_idx]:
            projected = defaultdict(float, load)
            for a, b in zip(candidate["path"], candidate["path"][1:]):
                projected[(a, b)] += demand_mbps
            peak, squared, _ = path_load_metrics(projected, capacity_mbps)
            mode_preference = 0 if candidate["mode"] != "union" else 1
            mode_tie = str(candidate["mode"])
            score = (
                peak, squared, candidate["stretch"], candidate["hops"],
                mode_preference, mode_tie, tuple(candidate["path"])
            )
            if best is None or score < best[0]:
                best = (score, candidate, projected)
        assert best is not None
        score, chosen, projected = best
        row = dict(chosen)
        row.update({
            "flow_index": flow_idx,
            "src": flows[flow_idx][0],
            "dst": flows[flow_idx][1],
            "projected_peak_utilization": score[0],
            "projected_sum_squared_utilization": score[1],
        })
        assignments[flow_idx] = row
        load = projected
    final_peak, final_sq, final_over = path_load_metrics(load, capacity_mbps)
    summary = {
        "max_util": final_peak,
        "sum_squared_util": final_sq,
        "over_capacity_links": final_over,
        "total_hops": sum(row["hops"] for row in assignments if row is not None),
        "mean_stretch": statistics.mean(row["stretch"] for row in assignments if row is not None),
        "plane_assigned_flows": sum(row["mode"] != "union" for row in assignments if row is not None),
    }
    return [row for row in assignments if row is not None], summary


def choose_reverse_route(
    graph: nx.Graph, planes: Sequence[nx.Graph], assignment: Mapping[str, object],
    max_paths_per_scope: int = 64,
) -> dict:
    """Use the same mode for the reverse direction; reverse the selected path."""
    path = list(assignment["path"])
    reverse = list(reversed(path))
    mode = assignment["mode"]
    plane = planes[mode] if mode != "union" else graph
    if not all(plane.has_edge(a, b) for a, b in zip(reverse, reverse[1:])):
        raise AssertionError("Reverse path is not contained in selected route scope")
    return {
        "mode": mode,
        "plane": mode if mode != "union" else "",
        "path": reverse,
        "hops": len(reverse) - 1,
        "stretch": assignment["stretch"],
    }


def shortest_backup_path(
    plane: nx.Graph,
    source: Node,
    dest: Node,
    forbidden_prefix: Sequence[Node] = (),
) -> Tuple[List[Node], bool]:
    """Return an SPF backup path, avoiding prefix nodes where possible.

    A path avoiding the previously traversed primary prefix is preferred to
    avoid physical switch revisits. If no such path exists, the ordinary SPF
    path is still forwarding-loop-free in its distinct backup-label state.
    """
    forbidden = set(forbidden_prefix)
    allowed = set(plane.nodes()) - forbidden
    allowed.add(source)
    allowed.add(dest)
    sub = plane.subgraph(allowed).copy()
    if nx.has_path(sub, source, dest):
        return nx.shortest_path(sub, source, dest), True
    return nx.shortest_path(plane, source, dest), False


def residual_failure_backup_path(
    graph: nx.Graph,
    failed_edge: Edge,
    current: Node,
    dest: Node,
    primary_prefix: Sequence[Node] = (),
) -> Tuple[List[Node], bool]:
    """Return an SPF suffix in G-e, avoiding the already traversed prefix if possible.

    PFJ with K connected spanning edge-disjoint planes has edge-connectivity
    lambda(G) >= K. Hence, for K >= 2, removing one edge leaves the union graph
    connected. The prefix-avoiding induced residual graph may be disconnected;
    in that case the function falls back to ordinary SPF in G-e.
    """
    u, v = norm_edge(*failed_edge)
    if not graph.has_edge(u, v):
        raise ValueError("The failed edge is not present in the union graph")
    residual = graph.copy()
    residual.remove_edge(u, v)
    forbidden = set(primary_prefix)
    allowed = set(graph.nodes()) - forbidden
    allowed.add(current)
    allowed.add(dest)
    reduced = residual.subgraph(allowed)
    if nx.has_path(reduced, current, dest):
        return nx.shortest_path(reduced, current, dest), True
    if not nx.has_path(residual, current, dest):
        raise AssertionError("PFJ residual union disconnected after one edge failure")
    return nx.shortest_path(residual, current, dest), False


def backup_options_for_primary_edge(
    planes: Sequence[nx.Graph],
    edge_owner: Mapping[Edge, int],
    current: Node,
    dest: Node,
    primary_edge: Edge,
    primary_prefix: Sequence[Node] = (),
) -> List[dict]:
    """Compute backup SPF suffixes in every plane except the failed edge's plane."""
    failed_plane = edge_owner[norm_edge(*primary_edge)]
    options = []
    for p_idx, plane in enumerate(planes):
        if p_idx == failed_plane:
            continue
        path, avoided = shortest_backup_path(plane, current, dest, primary_prefix)
        if any(norm_edge(a, b) == norm_edge(*primary_edge) for a, b in zip(path, path[1:])):
            raise AssertionError("A different edge-disjoint plane used the failed edge")
        dist = len(path) - 1
        options.append({
            "backup_plane": p_idx,
            "path": path,
            "hops": dist,
            "prefix_avoided": avoided,
            "failed_edge_plane": failed_plane,
        })
    options.sort(key=lambda x: (x["hops"], x["backup_plane"]))
    if not options:
        raise AssertionError("No cross-plane backup exists; K must be >=2")
    return options


def validate_primary_and_backup(
    graph: nx.Graph, planes: Sequence[nx.Graph], primary_path: Sequence[Node]
) -> List[dict]:
    """Validate every primary hop has a connected cross-plane backup suffix."""
    owner = edge_plane_map(planes)
    rows = []
    dest = primary_path[-1]
    for pos, (u, v) in enumerate(zip(primary_path, primary_path[1:])):
        edge = norm_edge(u, v)
        backups = backup_options_for_primary_edge(
            planes, owner, u, dest, edge, primary_path[:pos]
        )
        for backup in backups:
            rows.append({
                "failed_at": u,
                "failed_edge": "%d-%d" % edge,
                "failed_edge_plane": owner[edge],
                "backup_plane": backup["backup_plane"],
                "backup_suffix": "-".join(map(str, backup["path"])),
                "backup_suffix_hops": backup["hops"],
                "prefix_avoided": backup["prefix_avoided"],
                "complete_walk_hops": pos + backup["hops"],
                "complete_walk_stretch": (pos + backup["hops"]) / float(
                    nx.shortest_path_length(graph, primary_path[0], dest)
                ),
            })
    return rows


def choose_disjoint_pairs(n: int, count: int, seed: int) -> List[Tuple[int, int]]:
    if count > n // 2:
        raise ValueError("Cannot choose more than N/2 node-disjoint pairs")
    nodes = list(range(n))
    random.Random(seed).shuffle(nodes)
    return [(nodes[2 * i], nodes[2 * i + 1]) for i in range(count)]


def run_traffic_screen(
    graph: nx.Graph,
    planes: Sequence[nx.Graph],
    trials: int = 500,
    flows_per_trial: int = 6,
    demand_mbps: float = 90.0,
    capacity_mbps: float = 100.0,
    stretch_cap: float = 1.25,
    traffic_seed: int = 920261220,
    max_paths_per_scope: int = 64,
) -> Tuple[List[dict], List[dict]]:
    """Run the same seeded node-disjoint traffic matrices as the current screen."""
    rng = random.Random(traffic_seed)
    run_rows = []
    summary_rows = []
    for trial in range(trials):
        nodes = list(graph.nodes())
        rng.shuffle(nodes)
        flows = [(nodes[2 * i], nodes[2 * i + 1]) for i in range(flows_per_trial)]
        assignments, summary = greedy_assign_paths(
            graph, planes, flows, demand_mbps, capacity_mbps, stretch_cap,
            max_paths_per_scope
        )
        selected_stretches = [float(x["stretch"]) for x in assignments]
        run_rows.append({
            "trial": trial,
            "algorithm": "plane_aware_spf_all_equal_cost_paths",
            "classes_or_modes": ";".join(str(x["mode"]) for x in assignments),
            "max_directed_link_utilization": summary["max_util"],
            "over_capacity_directed_links": summary["over_capacity_links"],
            "sum_squared_directed_utilization": summary["sum_squared_util"],
            "total_hops": summary["total_hops"],
            "mean_stretch": summary["mean_stretch"],
            "max_selected_flow_stretch": max(selected_stretches, default=1.0),
            "nonunit_stretch_flows": sum(x > 1.0 + 1e-12 for x in selected_stretches),
            "plane_assigned_flows": summary["plane_assigned_flows"],
            "flows": ";".join("%d-%d" % x for x in flows),
            "routes": ";".join(
                "%d-%d:%s:%s" % (x["src"], x["dst"], x["mode"], "-".join(map(str, x["path"])))
                for x in assignments
            ),
        })
    max_util = [r["max_directed_link_utilization"] for r in run_rows]
    summary_rows.append({
        "algorithm": "plane_aware_spf_all_equal_cost_paths",
        "trials": trials,
        "mean_max_directed_utilization": statistics.mean(max_util),
        "workloads_with_any_overloaded_directed_link_pct":
            100.0 * sum(x > 1.0 for x in max_util) / float(trials),
        "mean_over_capacity_directed_links": statistics.mean(
            r["over_capacity_directed_links"] for r in run_rows
        ),
        "mean_sum_squared_directed_utilization": statistics.mean(
            r["sum_squared_directed_utilization"] for r in run_rows
        ),
        "mean_total_hops": statistics.mean(r["total_hops"] for r in run_rows),
        "mean_stretch": statistics.mean(r["mean_stretch"] for r in run_rows),
        "mean_plane_assigned_flows": statistics.mean(r["plane_assigned_flows"] for r in run_rows),
        "p95_max_selected_flow_stretch": sorted(
            r["max_selected_flow_stretch"] for r in run_rows
        )[int(0.95 * (len(run_rows) - 1))],
        "maximum_selected_flow_stretch": max(r["max_selected_flow_stretch"] for r in run_rows),
        "selected_nonunit_stretch_flows": sum(r["nonunit_stretch_flows"] for r in run_rows),
        "selected_flow_count": trials * flows_per_trial,
        "traffic_seed": traffic_seed,
        "demand_mbps": demand_mbps,
        "capacity_mbps": capacity_mbps,
        "stretch_cap": stretch_cap,
        "max_paths_per_scope": max_paths_per_scope,
    })
    return run_rows, summary_rows


def write_csv(path: Path, rows: Sequence[Mapping[str, object]]) -> None:
    if not rows:
        return
    fields = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--switches", type=int, default=30)
    ap.add_argument("--planes", type=int, default=2)
    ap.add_argument("--degree-per-plane", type=int, default=3)
    ap.add_argument("--seed", type=int, default=20261219)
    ap.add_argument("--topology-json", default=None)
    ap.add_argument("--screen-trials", type=int, default=500)
    ap.add_argument("--flows", type=int, default=6)
    ap.add_argument("--demand-mbps", type=float, default=90.0)
    ap.add_argument("--capacity-mbps", type=float, default=100.0)
    ap.add_argument("--stretch-cap", type=float, default=1.25)
    ap.add_argument("--traffic-seed", type=int, default=920261220)
    ap.add_argument("--max-paths-per-scope", type=int, default=64)
    ap.add_argument("--out", default="pa_spf_validate")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.topology_json:
        graph, planes = load_topology_json(Path(args.topology_json))
        attempts = []
    else:
        graph, planes, attempts = generate_factorized_graph(
            args.switches, args.degree_per_plane, args.planes, args.seed
        )
    topo_summary = validate_factorization(graph, planes)
    (out / "topology_summary.json").write_text(json.dumps({
        "topology": topo_summary,
        "factor_rejection_attempts": attempts,
        "topology_seed": args.seed,
    }, indent=2), encoding="utf-8")

    flows = choose_disjoint_pairs(graph.number_of_nodes(), args.flows, args.traffic_seed)
    hotspot_assignments, hotspot_summary = greedy_assign_paths(
        graph, planes, flows, args.demand_mbps, args.capacity_mbps, args.stretch_cap,
        args.max_paths_per_scope
    )
    write_csv(out / "screen_hotspot_assignment.csv", hotspot_assignments)
    run_rows, summary_rows = run_traffic_screen(
        graph, planes, args.screen_trials, args.flows, args.demand_mbps,
        args.capacity_mbps, args.stretch_cap, args.traffic_seed,
        args.max_paths_per_scope
    )
    write_csv(out / "graph_screen_runs.csv", run_rows)
    write_csv(out / "graph_screen_summary.csv", summary_rows)

    # Validate the fixed current-paper hotspot separately.
    hotspot = [(9, 11), (15, 0), (27, 12), (8, 16), (10, 2), (18, 13)]
    if graph.number_of_nodes() == 30:
        fixed_assignments, fixed_summary = greedy_assign_paths(
            graph, planes, hotspot, args.demand_mbps, args.capacity_mbps,
            args.stretch_cap, args.max_paths_per_scope
        )
        write_csv(out / "fixed_hotspot_assignment.csv", fixed_assignments)
        backup_rows = []
        for a in fixed_assignments:
            # Reverse uses the same path in the opposite direction.
            for b in validate_primary_and_backup(graph, planes, a["path"]):
                b.update({"src": a["src"], "dst": a["dst"], "primary_mode": a["mode"],
                          "primary_path": "-".join(map(str, a["path"]))})
                backup_rows.append(b)
        write_csv(out / "fixed_hotspot_backup_diagnostics.csv", backup_rows)
        (out / "fixed_hotspot_summary.json").write_text(json.dumps({
            "flows": hotspot,
            "assignments": fixed_assignments,
            "summary": fixed_summary,
        }, indent=2), encoding="utf-8")

    print("Topology:", topo_summary)
    print("PA-SPF graph screen:", summary_rows[0])
    print("Fixed hotspot assignment:")
    for a in fixed_assignments if graph.number_of_nodes() == 30 else hotspot_assignments:
        print("  %s->%s mode=%s path=%s stretch=%.3f" % (
            a["src"], a["dst"], a["mode"], a["path"], a["stretch"]
        ))
    print("Wrote validation results to", out)


if __name__ == "__main__":
    main()

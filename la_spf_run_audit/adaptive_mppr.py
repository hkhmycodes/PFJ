#!/usr/bin/env python3
"""Load-aware shortest-path-first MPPR (LA-SPF-MPPR) prototype.

The route class is selected once at flow ingress and remains fixed end-to-end.
Class 0 is an exact shortest-path arborescence. Classes 1..C-1 are weighted
shortest-path arborescences that prefer different PFJ planes and penalize
reuse of edges selected by earlier classes. All weights are strictly positive,
so each weighted arborescence is loop-free.

The class selector uses predicted/reserved directed-link load and imposes a
hard path-stretch limit. It is a heuristic for flow setup, not a guarantee of
global multi-commodity optimality.
"""
from __future__ import annotations

import hashlib
import itertools
import math
from collections import Counter
from typing import Dict, Iterable, List, Mapping, Sequence, Tuple

import networkx as nx

Node = int
Edge = Tuple[int, int]
RouteTable = Dict[Node, List[Dict[Node, Node]]]


def norm_edge(u: int, v: int) -> Edge:
    return (u, v) if u < v else (v, u)


def stable_int(*parts: object) -> int:
    payload = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")


def _plane_map(planes: Sequence[nx.Graph]) -> Dict[Edge, int]:
    mapping: Dict[Edge, int] = {}
    for plane_idx, plane in enumerate(planes):
        for u, v in plane.edges():
            e = norm_edge(u, v)
            if e in mapping:
                raise ValueError(f"PFJ factors overlap on edge {e}")
            mapping[e] = plane_idx
    return mapping


def build_la_spf_mppr_routes(
    graph: nx.Graph,
    planes: Sequence[nx.Graph],
    classes: int = 4,
    epsilon: float = 1.5,
    seed: int = 20261219,
) -> RouteTable:
    """Build a shortest-path primary and weighted plane-aware backup trees.

    For each destination t:
      * class 0 is an ordinary shortest-path arborescence;
      * each later class uses positive edge weights
        w(e)=1+epsilon when e was used by an earlier class or lies outside
        the class's preferred plane, and w(e)=1 otherwise.

    The class-c route follows a parent edge in a shortest-path tree of its
    positive weighted graph, hence weighted distance strictly decreases.
    The class is not changed at intermediate switches.
    """
    if classes < 1:
        raise ValueError("classes must be positive")
    if epsilon <= 0:
        raise ValueError("epsilon must be positive")
    if len(planes) < 1:
        raise ValueError("at least one PFJ plane is required")

    nodes = sorted(graph.nodes())
    if set(nodes) != set(range(len(nodes))):
        raise ValueError("This implementation expects integer nodes 0..N-1")
    plane_of = _plane_map(planes)
    if set(plane_of) != {norm_edge(u, v) for u, v in graph.edges()}:
        raise ValueError("The supplied planes do not exactly factor the union graph")

    routes: RouteTable = {}
    for dest in nodes:
        unweighted_dist = dict(nx.single_source_shortest_path_length(graph, dest))
        used: Counter[Edge] = Counter()
        per_class: List[Dict[Node, Node]] = []

        # Class 0: exact shortest paths, with deterministic tie-breaking.
        primary: Dict[Node, Node] = {}
        for u in nodes:
            if u == dest:
                continue
            candidates = [v for v in graph.neighbors(u)
                          if unweighted_dist[v] == unweighted_dist[u] - 1]
            if not candidates:
                raise AssertionError(f"No shortest-path successor for {u}->{dest}")
            candidates.sort(key=lambda v: stable_int(seed, "sp", dest, 0, u, v))
            primary[u] = candidates[0]
        per_class.append(primary)
        for u, v in primary.items():
            used[norm_edge(u, v)] += 1

        # Alternative classes: weighted shortest-path trees with plane/reuse bias.
        for cls in range(1, classes):
            preferred_plane = cls % len(planes)
            weighted = nx.Graph()
            weighted.add_nodes_from(nodes)
            # Insert edges in canonical sorted order so equal-cost Dijkstra
            # tie resolution does not depend on NetworkX's graph-edge iteration
            # order (which can differ across supported NetworkX releases).
            for u, v in sorted(norm_edge(a, b) for a, b in graph.edges()):
                e = (u, v)
                penalized = used[e] > 0 or plane_of[e] != preferred_plane
                weight = 1.0 + epsilon if penalized else 1.0
                weighted.add_edge(u, v, weight=weight)

            _, paths = nx.single_source_dijkstra(weighted, dest, weight="weight")
            nxt = {u: paths[u][-2] for u in nodes if u != dest}
            per_class.append(nxt)
            for u, v in nxt.items():
                used[norm_edge(u, v)] += 1

        routes[dest] = per_class

    validate_route_table(graph, routes)
    return routes


def extract_path(routes: RouteTable, source: int, dest: int, cls: int) -> List[int]:
    if source == dest:
        return [source]
    if dest not in routes or cls < 0 or cls >= len(routes[dest]):
        raise ValueError(f"Unknown destination/class: {dest}/{cls}")
    nxt = routes[dest][cls]
    path = [source]
    visited = {source}
    u = source
    while u != dest:
        if u not in nxt:
            raise AssertionError(f"Missing successor on route {source}->{dest}, class {cls}")
        u = nxt[u]
        if u in visited:
            raise AssertionError(f"Loop detected on route {source}->{dest}, class {cls}")
        visited.add(u)
        path.append(u)
        if len(path) > len(nxt) + 1:
            raise AssertionError("Route exceeded simple-path bound")
    return path


def validate_route_table(graph: nx.Graph, routes: RouteTable) -> None:
    nodes = sorted(graph.nodes())
    for dest in nodes:
        for cls in range(len(routes[dest])):
            for source in nodes:
                if source == dest:
                    continue
                path = extract_path(routes, source, dest, cls)
                if any(not graph.has_edge(a, b) for a, b in zip(path, path[1:])):
                    raise AssertionError(f"Nonphysical route: {path}")
                if cls == 0:
                    d = nx.shortest_path_length(graph, source, dest)
                    if len(path) - 1 != d:
                        raise AssertionError(f"Primary class is not shortest: {path}")


def path_stretch(graph: nx.Graph, path: Sequence[int]) -> float:
    if len(path) <= 1:
        return 1.0
    shortest = nx.shortest_path_length(graph, path[0], path[-1])
    return (len(path) - 1) / shortest


def select_flow_classes_greedy(
    graph: nx.Graph,
    routes: RouteTable,
    flows: Sequence[Tuple[int, int]],
    demand_mbps: Sequence[float] | None = None,
    link_capacity_mbps: float = 100.0,
    stretch_cap: float = 1.25,
    initial_load_mbps: Mapping[Edge, float] | None = None,
    failed_edges: Iterable[Edge] = (),
) -> Tuple[List[int], List[dict]]:
    """Greedily select one fixed route class per flow using projected link load.

    Flows with fewer eligible alternatives are processed first. Candidate paths
    must avoid failed edges and satisfy the hard stretch cap; class 0 guarantees
    a shortest-path option when the graph is connected and no failed edge
    disconnects that pair.

    Objective (lexicographic):
      1. minimum projected maximum directed-link utilization;
      2. minimum sum of squared projected directed-link utilizations;
      3. minimum hop stretch; 4. minimum hop count; 5. class index.

    The load state represents reserved/estimated data-plane demand. For equal
    rate flows this is equivalent to counting flow occupancy on each directed
    link. The assignment is pinned at ingress for the flow lifetime.
    """
    if link_capacity_mbps <= 0 or stretch_cap < 1.0:
        raise ValueError("link capacity must be positive and stretch_cap >= 1")
    if demand_mbps is None:
        demands = [0.9 * link_capacity_mbps] * len(flows)
    else:
        if len(demand_mbps) != len(flows):
            raise ValueError("demand_mbps must contain one value per flow")
        demands = [float(x) for x in demand_mbps]
        if any(x < 0 for x in demands):
            raise ValueError("flow demands cannot be negative")

    failed = {norm_edge(u, v) for u, v in failed_edges}
    load: Dict[Edge, float] = { (int(u), int(v)): float(x)
                               for (u, v), x in (initial_load_mbps or {}).items() }
    capacities: Dict[Edge, float] = {}
    for u, v in graph.edges():
        capacities[(u, v)] = link_capacity_mbps
        capacities[(v, u)] = link_capacity_mbps

    options: List[List[Tuple[int, List[int], float]]] = []
    for idx, (s, t) in enumerate(flows):
        if s not in graph or t not in graph or s == t:
            raise ValueError(f"Invalid flow pair at index {idx}: {(s, t)}")
        choices = []
        for cls in range(len(routes[t])):
            p = extract_path(routes, s, t, cls)
            if any(norm_edge(a, b) in failed for a, b in zip(p, p[1:])):
                continue
            stretch = path_stretch(graph, p)
            if stretch <= stretch_cap + 1e-12:
                choices.append((cls, p, stretch))
        if not choices:
            raise RuntimeError(
                f"No healthy route within stretch cap {stretch_cap} for {s}->{t}; "
                "increase the failure-mode cap or recompute routes"
            )
        options.append(choices)

    # Most constrained flows first; then highest demand and longest shortest path.
    order = sorted(
        range(len(flows)),
        key=lambda i: (len(options[i]), -demands[i],
                       -nx.shortest_path_length(graph, *flows[i]), flows[i][0], flows[i][1]),
    )

    assignments: List[int | None] = [None] * len(flows)
    trace: List[dict | None] = [None] * len(flows)
    for i in order:
        demand = demands[i]
        candidates = []
        for cls, path, stretch in options[i]:
            projected = dict(load)
            for u, v in zip(path, path[1:]):
                projected[(u, v)] = projected.get((u, v), 0.0) + demand
            # Include all directed links, not only this candidate's links, in
            # the peak-load metric so pre-existing hot links remain visible.
            utilizations = [projected.get(e, 0.0) / cap
                            for e, cap in capacities.items()]
            peak = max(utilizations, default=0.0)
            quadratic = sum(x * x for x in utilizations)
            score = (peak, quadratic, stretch, len(path) - 1, cls)
            candidates.append((score, cls, path, projected))
        score, cls, path, projected = min(candidates, key=lambda x: x[0])
        assignments[i] = cls
        trace[i] = {
            "flow_index": i,
            "src": flows[i][0],
            "dst": flows[i][1],
            "class": cls,
            "path": path,
            "hops": len(path) - 1,
            "stretch": path_stretch(graph, path),
            "projected_peak_utilization": score[0],
            "projected_sum_squared_utilization": score[1],
        }
        load = projected

    return [int(x) for x in assignments], [x for x in trace if x is not None]


def evaluate_assignment(
    graph: nx.Graph,
    routes: RouteTable,
    flows: Sequence[Tuple[int, int]],
    classes: Sequence[int],
    demand_mbps: Sequence[float] | None = None,
    link_capacity_mbps: float = 100.0,
) -> dict:
    if len(flows) != len(classes):
        raise ValueError("flows and classes must have the same length")
    if demand_mbps is None:
        demands = [0.9 * link_capacity_mbps] * len(flows)
    else:
        demands = [float(x) for x in demand_mbps]
    load = Counter()
    total_hops = 0
    stretches = []
    for (s, t), cls, demand in zip(flows, classes, demands):
        path = extract_path(routes, s, t, int(cls))
        total_hops += len(path) - 1
        stretches.append(path_stretch(graph, path))
        for edge in zip(path, path[1:]):
            load[edge] += demand
    utilizations = [x / link_capacity_mbps for x in load.values()]
    return {
        "max_directed_link_utilization": max(utilizations, default=0.0),
        "over_capacity_directed_links": sum(x > link_capacity_mbps for x in load.values()),
        "sum_squared_directed_utilization": sum(x * x for x in utilizations),
        "total_hops": total_hops,
        "mean_stretch": sum(stretches) / len(stretches) if stretches else 1.0,
        "mean_flow_demand_mbps": sum(demands) / len(demands) if demands else 0.0,
    }

"""Fast, loop-free Union-Potential forwarding primitives.

The module separates destination-dependent potential construction from the
per-hop forwarding operation.  For a fixed destination and m, build a
SuccessorIndex once; each route then follows precomputed strictly-descending
neighbor lists instead of rescanning the physical adjacency at every hop.

It also implements sequential Edge-Repulsion: later paths for the same
(source, destination) pair pay a penalty for reusing undirected edges already
used by earlier paths.  Every candidate remains strictly potential-descending,
so the original loop-freedom and delivery proof is unchanged.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from .mppr import stable_priority


@dataclass(frozen=True)
class SuccessorIndex:
    """Per-node descending-neighbor lists for one destination/potential."""
    all_descending: tuple[tuple[int, ...], ...]
    steepest: tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class FastRoute:
    path: tuple[int, ...]
    initial_potential: int
    candidate_counts: tuple[int, ...]


def build_successor_index(
    adjacency: Sequence[Sequence[int]], potential: Sequence[int]
) -> SuccessorIndex:
    """Compile admissible next-hops in O(E) for one destination.

    For every vertex v, all_descending[v] contains exactly neighbors u with
    Phi(u) < Phi(v). steepest[v] retains the minimum-Phi subset.  The index is
    valid only for the exact potential vector used to build it.
    """
    n = len(adjacency)
    if len(potential) != n:
        raise ValueError("Potential vector and adjacency size differ.")
    all_rows: list[tuple[int, ...]] = []
    steep_rows: list[tuple[int, ...]] = []
    for v, neighbors in enumerate(adjacency):
        pv = int(potential[v])
        desc = tuple(int(u) for u in neighbors if int(potential[u]) < pv)
        all_rows.append(desc)
        if desc:
            best = min(int(potential[u]) for u in desc)
            steep_rows.append(tuple(u for u in desc if int(potential[u]) == best))
        else:
            steep_rows.append(tuple())
    return SuccessorIndex(tuple(all_rows), tuple(steep_rows))


def _stable_index(seed: int, flow_id: int, source: int, target: int,
                  current: int, count: int, domain: int) -> int:
    if count <= 0:
        raise ValueError("Cannot select from an empty candidate list.")
    return stable_priority(seed, flow_id, source, target, current, domain) % count


def route_compiled(
    index: SuccessorIndex,
    potential: Sequence[int],
    source: int,
    target: int,
    *,
    tie_seed: int,
    flow_id: int,
    policy: str = "flow_hash",
) -> FastRoute:
    """Fast route using a precompiled successor index.

    Policies:
      * ``steepest``: choose among minimum-potential descending neighbors.
      * ``flow_hash``: choose among all descending neighbors using one stable
        hash per hop (rather than hashing every candidate).

    The function intentionally omits a visited set: strict integer-potential
    descent is itself a proof that a node cannot be revisited.  The experiment
    runner independently validates produced paths.
    """
    n = len(index.all_descending)
    if len(potential) != n:
        raise ValueError("Potential vector and successor index size differ.")
    if not (0 <= source < n and 0 <= target < n):
        raise ValueError("Source or target is outside the graph.")
    if int(potential[target]) != 0:
        raise ValueError("Destination potential must be zero.")
    if policy not in {"steepest", "flow_hash"}:
        raise ValueError("policy must be steepest or flow_hash")

    initial = int(potential[source])
    if source == target:
        return FastRoute((source,), initial, tuple())
    if initial <= 0:
        raise RuntimeError("A non-destination node must have positive potential")

    rows = index.steepest if policy == "steepest" else index.all_descending
    path = [int(source)]
    counts: list[int] = []
    current = int(source)
    while current != target:
        candidates = rows[current]
        if not candidates:
            raise RuntimeError(
                f"No descending successor at node {current}, Phi={potential[current]}"
            )
        counts.append(len(candidates))
        nxt = candidates[_stable_index(
            tie_seed, flow_id, source, target, current, len(candidates),
            0x53554343455353 if policy == "steepest" else 0x464C4F5748415348,
        )]
        # Cheap invariant check; remove only in a separate production build if
        # profiling shows it matters. It is O(1) and useful for reproducibility.
        if int(potential[nxt]) >= int(potential[current]):
            raise AssertionError("Compiled successor violates strict descent")
        path.append(nxt)
        current = nxt
        if len(path) - 1 > initial:
            raise AssertionError("Route exceeded initial-potential bound")
    return FastRoute(tuple(path), initial, tuple(counts))


def route_edge_repulsion(
    index: SuccessorIndex,
    potential: Sequence[int],
    source: int,
    target: int,
    *,
    tie_seed: int,
    flow_id: int,
    used_edges: Counter[tuple[int, int]],
    penalty: float = 1.5,
) -> FastRoute:
    """Route with potential-constrained edge-reuse penalties.

    For each hop, candidates must strictly decrease Phi. Among them, choose
    the candidate minimizing Phi(u) + penalty * usage({v,u}); hash breaks ties.
    The first path in a batch sees zero usage and therefore behaves as a
    steepest route. Later paths avoid links used by earlier paths when the
    potential penalty permits. This encourages diversity but does NOT prove
    edge-disjointness.
    """
    n = len(index.all_descending)
    if len(potential) != n:
        raise ValueError("Potential vector and successor index size differ.")
    if penalty < 0:
        raise ValueError("penalty must be non-negative")
    if not (0 <= source < n and 0 <= target < n):
        raise ValueError("Source or target is outside the graph.")
    if int(potential[target]) != 0:
        raise ValueError("Destination potential must be zero.")

    initial = int(potential[source])
    if source == target:
        return FastRoute((source,), initial, tuple())
    if initial <= 0:
        raise RuntimeError("A non-destination node must have positive potential")

    path = [int(source)]
    counts: list[int] = []
    current = int(source)
    while current != target:
        candidates = index.all_descending[current]
        if not candidates:
            raise RuntimeError(f"No descending successor at node {current}")
        counts.append(len(candidates))
        # Only O(degree) local scoring. The candidate set is already compiled.
        scores = [
            (int(potential[u]) + penalty * used_edges[(min(current, u), max(current, u))])
            for u in candidates
        ]
        best_score = min(scores)
        best = [u for u, score in zip(candidates, scores) if score == best_score]
        nxt = best[_stable_index(
            tie_seed, flow_id, source, target, current, len(best), 0x4544474552455055
        )]
        if int(potential[nxt]) >= int(potential[current]):
            raise AssertionError("Edge-repulsion choice violates strict descent")
        path.append(nxt)
        current = nxt
        if len(path) - 1 > initial:
            raise AssertionError("Route exceeded initial-potential bound")
    return FastRoute(tuple(path), initial, tuple(counts))


def route_repulsion_batch(
    index: SuccessorIndex,
    potential: Sequence[int],
    source: int,
    target: int,
    *,
    tie_seed: int,
    flow_count: int,
    penalty: float = 1.5,
) -> list[FastRoute]:
    """Generate a deterministic path set, discouraging reuse across routes."""
    if flow_count < 1:
        raise ValueError("flow_count must be positive")
    used: Counter[tuple[int, int]] = Counter()
    results: list[FastRoute] = []
    for flow_id in range(flow_count):
        route = route_edge_repulsion(
            index, potential, source, target, tie_seed=tie_seed,
            flow_id=flow_id, used_edges=used, penalty=penalty,
        )
        results.append(route)
        for u, v in zip(route.path[:-1], route.path[1:]):
            used[(min(u, v), max(u, v))] += 1
    return results


def route_plane_indexed_repulsion_batch(
    successor_indexes: Sequence[SuccessorIndex],
    plane_potentials: Sequence[Sequence[int]],
    source: int,
    target: int,
    *,
    tie_seed: int,
    flow_count: int,
    penalty: float = 1.5,
) -> list[FastRoute]:
    """Generate a diverse route set using one fixed potential per flow.

    Flow f uses potential/index f mod K, but may traverse any physical union
    edge that decreases that fixed potential. A shared edge-usage counter
    discourages later routes from reusing previously selected undirected edges.
    Each route therefore has its own loop-freedom proof, and the batch adds a
    greedy diversity bias without claiming edge-disjointness.
    """
    if len(successor_indexes) != len(plane_potentials) or not successor_indexes:
        raise ValueError("Need one potential vector per successor index")
    if flow_count < 1:
        raise ValueError("flow_count must be positive")
    used: Counter[tuple[int, int]] = Counter()
    results: list[FastRoute] = []
    k = len(successor_indexes)
    for flow_id in range(flow_count):
        pid = flow_id % k
        route = route_edge_repulsion(
            successor_indexes[pid], plane_potentials[pid], source, target,
            tie_seed=tie_seed, flow_id=flow_id, used_edges=used, penalty=penalty,
        )
        results.append(route)
        for u, v in zip(route.path[:-1], route.path[1:]):
            used[(min(u, v), max(u, v))] += 1
    return results


@dataclass(frozen=True)
class PotentialArborescence:
    """Destination-rooted forwarding tree represented by one next-hop per node."""
    next_hop: tuple[int, ...]
    plane_id: int
    target: int
    selected_edges: frozenset[tuple[int, int]]
    reused_edges: frozenset[tuple[int, int]]
    fallback_nodes: int
    route_class: int = -1


def build_potential_arborescences(
    union_adjacency: Sequence[Sequence[int]],
    plane_potentials: Sequence[Sequence[int]],
    target: int,
    *,
    tie_seed: int,
    edge_penalty: float = 6.0,
    strict_avoid_used: bool = False,
    class_count: int | None = None,
) -> list[PotentialArborescence]:
    """Build proactive destination-rooted arborescences for route classes.

    Route class c uses fixed potential plane_potentials[c % K]. It may use any
    physical union edge that strictly decreases that potential. Trees are built
    sequentially and share an undirected-edge usage counter, so later classes
    can avoid/reduce reuse. By default class_count=K (one class per plane).

    Increasing class_count provides more FIB alternatives but increases build
    work and per-switch entries linearly. Neither soft penalties nor strict
    local avoidance guarantee globally edge-disjoint arborescences unless every
    node has an unused descending edge at every later class.
    """
    n = len(union_adjacency)
    if not (0 <= target < n):
        raise ValueError("target is outside the graph")
    if not plane_potentials or len(plane_potentials) == 0:
        raise ValueError("At least one plane potential is required")
    if any(len(p) != n for p in plane_potentials):
        raise ValueError("All plane potential vectors must match graph size")
    if edge_penalty < 0:
        raise ValueError("edge_penalty must be non-negative")
    classes = len(plane_potentials) if class_count is None else int(class_count)
    if classes < 1:
        raise ValueError("class_count must be positive")

    used: Counter[tuple[int, int]] = Counter()
    trees: list[PotentialArborescence] = []
    for route_class in range(classes):
        plane_id = route_class % len(plane_potentials)
        potential = plane_potentials[plane_id]
        if int(potential[target]) != 0:
            raise ValueError("Each plane potential must be zero at the destination")
        next_hop = [-1] * n
        next_hop[target] = target
        selected: set[tuple[int, int]] = set()
        previously_used = set(used.keys())
        fallback_nodes = 0
        for v in range(n):
            if v == target:
                continue
            pv = int(potential[v])
            candidates = [int(u) for u in union_adjacency[v] if int(potential[u]) < pv]
            if not candidates:
                raise RuntimeError(
                    f"No descending neighbor for plane={plane_id}, v={v}, target={target}"
                )
            if strict_avoid_used:
                unused = [u for u in candidates if used[(min(v,u),max(v,u))] == 0]
                if unused:
                    pool = unused
                else:
                    # No unused descending edge exists at this vertex; reuse is
                    # necessary to preserve guaranteed delivery.
                    fallback_nodes += 1
                    pool = candidates
                best_usage = min(used[(min(v,u),max(v,u))] for u in pool)
                pool = [u for u in pool if used[(min(v,u),max(v,u))] == best_usage]
                best_potential = min(int(potential[u]) for u in pool)
                pool = [u for u in pool if int(potential[u]) == best_potential]
            else:
                scores = [int(potential[u]) + edge_penalty * used[(min(v,u),max(v,u))]
                          for u in candidates]
                best_score = min(scores)
                pool = [u for u,score in zip(candidates,scores) if score == best_score]
            chosen = pool[stable_priority(tie_seed, target, route_class, v, len(pool), 0x4152424F) % len(pool)]
            edge = (min(v, chosen), max(v, chosen))
            next_hop[v] = chosen
            selected.add(edge)
            used[edge] += 1
        reused_edges = frozenset(selected.intersection(previously_used))
        tree = PotentialArborescence(
            tuple(next_hop), plane_id, target, frozenset(selected),
            reused_edges, fallback_nodes, route_class,
        )
        # Structural validation: each node reaches target in at most N-1 hops.
        for source in range(n):
            current = source
            steps = 0
            while current != target:
                nxt = tree.next_hop[current]
                if nxt < 0 or int(potential[nxt]) >= int(potential[current]):
                    raise AssertionError("Arborescence next-hop violates potential descent")
                current = nxt
                steps += 1
                if steps >= n:
                    raise AssertionError("Arborescence failed to reach its root")
        trees.append(tree)
    return trees


def route_via_arborescence(tree: PotentialArborescence, source: int) -> tuple[int, ...]:
    """Follow a preinstalled destination-rooted arborescence in O(path length)."""
    n = len(tree.next_hop)
    if not 0 <= source < n:
        raise ValueError("source is outside the arborescence")
    target = tree.target
    path = [source]
    current = source
    while current != target:
        current = tree.next_hop[current]
        if current < 0:
            raise RuntimeError("Missing next-hop in arborescence")
        path.append(current)
        if len(path) > n:
            raise RuntimeError("Arborescence route exceeded N hops")
    return tuple(path)

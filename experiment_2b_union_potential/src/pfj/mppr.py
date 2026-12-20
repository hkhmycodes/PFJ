"""Potential-based multi-plane routing primitives used in Experiment 2.

For each routing plane, the module builds several randomized BFS spanning trees.
For a destination t, the potential of node v is the minimum tree distance from v
    Phi_m(v,t) = min_{j <= m} d_Tj(v,t).
A forwarding step is permitted only to a neighbor with strictly smaller
potential. The implementation chooses a minimum-potential neighbor (steepest
descent), breaking ties with a deterministic flow-stable integer mixer.

The code assumes vertices are labelled 0, ..., n-1, as in pfj.graphs.
"""

from __future__ import annotations

import random
from collections import deque
from typing import Iterable, Sequence

import networkx as nx

_MASK64 = (1 << 64) - 1


def _mix64(x: int) -> int:
    """SplitMix64 finalizer; deterministic across Python processes/platforms."""
    x = (x + 0x9E3779B97F4A7C15) & _MASK64
    x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & _MASK64
    return x ^ (x >> 31)


def stable_priority(seed: int, *values: int) -> int:
    """Return a reproducible pseudo-random priority for an integer tuple."""
    x = int(seed) & _MASK64
    for value in values:
        y = int(value) & _MASK64
        x ^= (y + 0x9E3779B97F4A7C15 + ((x << 6) & _MASK64) + (x >> 2)) & _MASK64
        x = _mix64(x)
    return x


def graph_adjacency(G: nx.Graph) -> list[list[int]]:
    """Convert a graph on vertices 0..n-1 into sorted adjacency lists."""
    n = G.number_of_nodes()
    expected = set(range(n))
    if set(G.nodes()) != expected:
        raise ValueError("Graph nodes must be labelled consecutively as 0..n-1.")
    if G.is_directed() or G.is_multigraph():
        raise ValueError("MPPR expects a simple undirected graph.")
    return [sorted(int(u) for u in G.neighbors(v)) for v in range(n)]


def randomized_bfs_tree(
    G: nx.Graph,
    *,
    root: int,
    seed: int,
) -> nx.Graph:
    """Construct a BFS spanning tree with randomized neighbor visitation order.

    The root and randomized adjacency order make the tree reproducible but
    distinct across tree indices in normal operation. A graph connectivity
    check is performed rather than silently returning a partial tree.
    """
    n = G.number_of_nodes()
    if set(G.nodes()) != set(range(n)):
        raise ValueError("Graph nodes must be labelled consecutively as 0..n-1.")
    if root not in G:
        raise ValueError(f"Root {root} is not in the graph.")
    if not nx.is_connected(G):
        raise ValueError("A BFS spanning tree requires a connected graph.")

    rng = random.Random(seed)
    neighbors: list[list[int]] = []
    for v in range(n):
        row = list(G.neighbors(v))
        rng.shuffle(row)
        neighbors.append(row)

    visited = bytearray(n)
    visited[root] = 1
    queue: deque[int] = deque([root])
    tree_edges: list[tuple[int, int]] = []

    while queue:
        v = queue.popleft()
        for u in neighbors[v]:
            if not visited[u]:
                visited[u] = 1
                tree_edges.append((v, u))
                queue.append(u)

    if len(tree_edges) != n - 1 or not all(visited):
        raise RuntimeError("BFS did not produce a spanning tree; input graph may be disconnected.")

    T = nx.Graph()
    T.add_nodes_from(range(n))
    T.add_edges_from(tree_edges)
    T.graph.update({"root": root, "seed": seed, "construction": "randomized_bfs"})
    return T


def tree_adjacency(T: nx.Graph) -> list[list[int]]:
    """Return adjacency lists for a spanning tree on 0..n-1."""
    return graph_adjacency(T)


def tree_distances_from_target(tree_adj: Sequence[Sequence[int]], target: int) -> list[int]:
    """Compute d_T(v,target) for every vertex in O(n) time on a tree."""
    n = len(tree_adj)
    if not 0 <= target < n:
        raise ValueError("Target is outside the tree vertex range.")
    distances = [-1] * n
    distances[target] = 0
    stack = [target]
    while stack:
        v = stack.pop()
        next_distance = distances[v] + 1
        for u in tree_adj[v]:
            if distances[u] == -1:
                distances[u] = next_distance
                stack.append(u)
    if any(distance < 0 for distance in distances):
        raise ValueError("The supplied tree is disconnected.")
    return distances


def potential_snapshots_from_adjacencies(
    tree_adjs: Sequence[Sequence[Sequence[int]]],
    target: int,
    m_values: Iterable[int],
) -> dict[int, list[int]]:
    """Return Phi_m(v,target) vectors for requested nested tree counts.

    m_values must be positive and no larger than len(trees). The same first m
    trees are used for each requested m, giving a paired/nested comparison.
    """
    requested = sorted(set(int(m) for m in m_values))
    if not requested or requested[0] < 1:
        raise ValueError("m_values must contain positive integers.")
    if requested[-1] > len(tree_adjs):
        raise ValueError("Not enough reference trees for the largest requested m.")

    potential: list[int] | None = None
    snapshots: dict[int, list[int]] = {}
    requested_set = set(requested)

    for index, tree_adj in enumerate(tree_adjs, start=1):
        distances = tree_distances_from_target(tree_adj, target)
        if potential is None:
            potential = distances
        else:
            potential = [min(old, new) for old, new in zip(potential, distances)]
        if index in requested_set:
            snapshots[index] = potential.copy()

    return snapshots



def potential_snapshots(
    trees: Sequence[nx.Graph],
    target: int,
    m_values: Iterable[int],
) -> dict[int, list[int]]:
    """Convenience wrapper accepting NetworkX tree objects."""
    return potential_snapshots_from_adjacencies(
        [tree_adjacency(tree) for tree in trees], target, m_values
    )

def route_by_potential(
    plane_adj: Sequence[Sequence[int]],
    potential: Sequence[int],
    source: int,
    target: int,
    *,
    tie_seed: int,
    plane_id: int,
) -> tuple[list[int], int]:
    """Route from source to target using strict potential descent.

    At each hop, choose a neighbor with minimum potential among all neighbors
    whose potential is strictly smaller than the current node's potential.
    Equal-potential candidates are resolved with a stable, flow-specific hash.

    Returns (node_path, initial_potential). Raises RuntimeError on any
    violation of the progress invariant.
    """
    n = len(plane_adj)
    if len(potential) != n:
        raise ValueError("Potential vector and graph size differ.")
    if not (0 <= source < n and 0 <= target < n):
        raise ValueError("Source or target is outside the graph.")
    if potential[target] != 0:
        raise ValueError("Potential at the destination must be zero.")

    initial = int(potential[source])
    if source == target:
        return [source], initial
    if initial <= 0:
        raise RuntimeError("A non-destination node has non-positive potential.")

    path = [source]
    current = source
    visited = {source}

    while current != target:
        current_phi = potential[current]
        descending = [u for u in plane_adj[current] if potential[u] < current_phi]
        if not descending:
            raise RuntimeError(
                f"No descending next-hop at node {current}, target={target}, "
                f"potential={current_phi}."
            )

        best_phi = min(potential[u] for u in descending)
        best = [u for u in descending if potential[u] == best_phi]
        nxt = min(
            best,
            key=lambda u: stable_priority(
                tie_seed, plane_id, source, target, current, u
            ),
        )

        if nxt in visited:
            raise RuntimeError("Loop detected despite strict potential descent.")
        if not potential[nxt] < current_phi:
            raise RuntimeError("Potential did not strictly decrease.")

        path.append(nxt)
        visited.add(nxt)
        current = nxt

        if len(path) - 1 > initial:
            raise RuntimeError("Route exceeded its initial-potential hop bound.")
        if len(path) > n:
            raise RuntimeError("Route exceeded the number of graph vertices.")

    return path, initial


def path_edges(path: Sequence[int]) -> set[tuple[int, int]]:
    """Return canonical undirected edges used by a node path."""
    return {
        (u, v) if u < v else (v, u)
        for u, v in zip(path[:-1], path[1:])
    }


def verify_path_in_plane(path: Sequence[int], G: nx.Graph) -> bool:
    """Check that a node path uses only links present in G and has no repeats."""
    if not path or len(set(path)) != len(path):
        return False
    return all(G.has_edge(u, v) for u, v in zip(path[:-1], path[1:]))

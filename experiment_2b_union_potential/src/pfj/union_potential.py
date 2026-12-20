"""Union-Potential MPPR: routing over the full factorized PFJ union.

For connected, spanning, edge-disjoint planes G_i and m spanning reference
  trees T_{i,j} per plane, define
  Phi_U(v,t) = min_{i=1..K, j=1..m} d_{T_{i,j}}(v,t).

A forwarding hop is admissible iff it strictly decreases Phi_U. Two
selection policies are implemented:
  * steepest: choose a minimum-potential admissible neighbor;
  * flow_hash: choose among all admissible neighbors using a stable flow hash.

Both policies satisfy the same loop-freedom and delivery proof because every
chosen hop strictly decreases the same non-negative integer potential.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .mppr import stable_priority


@dataclass(frozen=True)
class UnionRoute:
    path: list[int]
    initial_potential: int
    descending_candidate_counts: tuple[int, ...]


def union_potential_from_plane_potentials(
    plane_potentials: Sequence[Sequence[int]],
) -> list[int]:
    """Pointwise minimum of plane-specific potentials for one destination."""
    if not plane_potentials:
        raise ValueError("At least one plane potential is required.")
    n = len(plane_potentials[0])
    if any(len(vector) != n for vector in plane_potentials):
        raise ValueError("All plane potential vectors must have equal length.")
    return [min(int(vector[v]) for vector in plane_potentials) for v in range(n)]


def route_by_union_potential(
    union_adj: Sequence[Sequence[int]],
    potential: Sequence[int],
    source: int,
    target: int,
    *,
    tie_seed: int,
    flow_id: int,
    policy: str = "flow_hash",
) -> UnionRoute:
    """Route on the full PFJ union using strict Union-Potential descent.

    Parameters
    ----------
    union_adj:
        Adjacency lists for the full physical union graph.
    potential:
        Phi_U(v,target) for every vertex.
    policy:
        ``steepest`` chooses the smallest potential among descending
        neighbors, while ``flow_hash`` hashes across *all* descending
        neighbors. Both preserve strict descent. The latter is intended to
        expose route diversity across flow IDs; it does not guarantee
        edge-disjointness.

    Returns
    -------
    UnionRoute with the path, initial potential and number of admissible
    next-hops seen at each forwarding step.
    """
    n = len(union_adj)
    if len(potential) != n:
        raise ValueError("Potential vector and graph size differ.")
    if not (0 <= source < n and 0 <= target < n):
        raise ValueError("Source or target is outside the graph.")
    if policy not in {"steepest", "flow_hash"}:
        raise ValueError("policy must be 'steepest' or 'flow_hash'.")
    if int(potential[target]) != 0:
        raise ValueError("Union potential at the destination must be zero.")

    initial = int(potential[source])
    if source == target:
        return UnionRoute([source], initial, tuple())
    if initial <= 0:
        raise RuntimeError("A non-destination node has non-positive potential.")

    path = [source]
    visited = {source}
    current = source
    candidate_counts: list[int] = []

    while current != target:
        current_phi = int(potential[current])
        descending = [u for u in union_adj[current] if int(potential[u]) < current_phi]
        if not descending:
            raise RuntimeError(
                f"No descending union next-hop at node {current}, target={target}, "
                f"potential={current_phi}. This violates the spanning-tree lemma."
            )
        candidate_counts.append(len(descending))

        if policy == "steepest":
            best_phi = min(int(potential[u]) for u in descending)
            candidates = [u for u in descending if int(potential[u]) == best_phi]
        else:
            candidates = descending

        nxt = min(
            candidates,
            key=lambda u: stable_priority(
                tie_seed,
                flow_id,
                source,
                target,
                current,
                u,
                0x554E494F4E,  # "UNION" domain separator
            ),
        )

        if nxt in visited:
            raise RuntimeError("Loop detected despite strict Union-Potential descent.")
        if int(potential[nxt]) >= current_phi:
            raise RuntimeError("Union potential did not strictly decrease.")

        path.append(nxt)
        visited.add(nxt)
        current = nxt

        if len(path) - 1 > initial:
            raise RuntimeError("Route exceeded its initial Union-Potential bound.")
        if len(path) > n:
            raise RuntimeError("Route exceeded the number of graph vertices.")

    return UnionRoute(path, initial, tuple(candidate_counts))


def canonical_edge(u: int, v: int) -> tuple[int, int]:
    return (u, v) if u < v else (v, u)


def route_plane_sequence(
    path: Sequence[int], edge_to_plane: dict[tuple[int, int], int]
) -> list[int]:
    """Return plane ID for each path edge; raises if an edge is unclassified."""
    labels: list[int] = []
    for u, v in zip(path[:-1], path[1:]):
        edge = canonical_edge(int(u), int(v))
        if edge not in edge_to_plane:
            raise ValueError(f"Path contains an edge absent from PFJ factors: {edge}")
        labels.append(edge_to_plane[edge])
    return labels


def plane_transition_count(labels: Sequence[int]) -> int:
    """Count changes of factor/plane between consecutive path edges."""
    return sum(a != b for a, b in zip(labels[:-1], labels[1:]))

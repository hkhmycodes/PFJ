"""Graph generators for conventional random-regular and PFJ topologies.

The initial PFJ sampler is construction-based, not a uniform sampler over all
connected q-regular factors. It uses a randomly relabelled Walecki decomposition
of the complete graph to select edge-disjoint Hamiltonian cycles and perfect
matchings. This gives explicit connected q-regular factors while keeping all
factors edge-disjoint.
"""

from __future__ import annotations

import random
from typing import Iterable

import networkx as nx

Edge = tuple[int, int]


def canonical_edge(u: int, v: int) -> Edge:
    if u == v:
        raise ValueError("Self-loops are not permitted.")
    return (u, v) if u < v else (v, u)


def _walecki_decomposition(
    n: int, rng: random.Random
) -> tuple[list[list[Edge]], list[Edge] | None]:
    """Return edge-disjoint Walecki Hamilton cycles and (for even n) a 1-factor.

    The decomposition partitions all edges of K_n into Hamiltonian cycles
    and, when n is even, one perfect matching. A random vertex relabelling
    randomizes the labels while preserving the exact decomposition.
    """
    if n < 4:
        raise ValueError("Walecki construction requires at least 4 vertices.")

    inf = n - 1
    if n % 2 == 1:
        m = (n - 1) // 2
        modulus = n - 1  # 2m
        cycle_count = m
    else:
        m = n // 2
        modulus = n - 1  # 2m-1
        cycle_count = m - 1

    base_cycles: list[list[int]] = []
    for r in range(cycle_count):
        order = [inf, r]
        for j in range(1, m):
            order.append((r - j) % modulus)
            order.append((r + j) % modulus)
        if n % 2 == 1:
            order.append((r - m) % modulus)
        if len(order) != n:
            raise AssertionError(f"Invalid Walecki cycle length for n={n}: {len(order)}")
        base_cycles.append(order)

    relabel = list(range(n))
    rng.shuffle(relabel)
    cycles: list[list[Edge]] = []
    all_seen: set[Edge] = set()
    for order in base_cycles:
        mapped = [relabel[v] for v in order]
        edges = [canonical_edge(mapped[i], mapped[(i + 1) % n]) for i in range(n)]
        if len(set(edges)) != n or (set(edges) & all_seen):
            raise AssertionError("Walecki construction produced overlapping cycle edges.")
        all_seen.update(edges)
        cycles.append(edges)

    matching: list[Edge] | None = None
    if n % 2 == 0:
        # In K_{2m}, the leftover 1-factor is {inf,n-2} plus symmetric pairs.
        base_matching = [(inf, n - 2)]
        base_matching.extend((i, n - 3 - i) for i in range((n - 2) // 2))
        mapped_matching = [canonical_edge(relabel[u], relabel[v]) for u, v in base_matching]
        if len(mapped_matching) != n // 2 or (set(mapped_matching) & all_seen):
            raise AssertionError("Walecki 1-factor construction is invalid.")
        matching = mapped_matching
        all_seen.update(matching)

    # Verify the decomposition covers all edges of K_n exactly once.
    expected = n * (n - 1) // 2
    if len(all_seen) != expected:
        raise AssertionError(
            f"Walecki decomposition covered {len(all_seen)} edges, expected {expected}."
        )
    return cycles, matching


def _alternating_matchings(cycle_edges: list[Edge], n: int) -> tuple[list[Edge], list[Edge]]:
    """Split an even-length Hamiltonian cycle into its two perfect matchings."""
    adjacency: dict[int, list[int]] = {v: [] for v in range(n)}
    for u, v in cycle_edges:
        adjacency[u].append(v)
        adjacency[v].append(u)
    if any(len(neighbors) != 2 for neighbors in adjacency.values()):
        raise ValueError("Input edges do not form a 2-regular spanning cycle.")

    # Walk the cycle from the smallest vertex; its two neighbors determine
    # the orientation. Any orientation gives the same pair up to swapping.
    start = min(adjacency)
    order = [start]
    previous = None
    current = start
    while True:
        candidates = [v for v in adjacency[current] if v != previous]
        nxt = min(candidates) if previous is None else candidates[0]
        if nxt == start:
            break
        if nxt in order:
            raise ValueError("Input edges contain more than one cycle.")
        order.append(nxt)
        previous, current = current, nxt
        if len(order) > n:
            raise ValueError("Invalid cycle traversal.")
    if len(order) != n or n % 2:
        raise ValueError("An even-length Hamiltonian cycle is required.")
    matching_a = [canonical_edge(order[i], order[i + 1]) for i in range(0, n, 2)]
    matching_b = [canonical_edge(order[i], order[(i + 1) % n]) for i in range(1, n, 2)]
    return matching_a, matching_b


def generate_walecki_pfj(
    n: int,
    k: int,
    q: int,
    seed: int,
) -> tuple[nx.Graph, list[nx.Graph]]:
    """Generate a Walecki-based PFJ graph as a union of K disjoint connected q-regular factors.

    Parameters
    ----------
    n:
        Number of switches (vertices).
    k:
        Number of routing planes/factors.
    q:
        Degree within each plane. The total physical degree is d = k*q.
        q >= 3 is required for the intended expander-oriented study.
    seed:
        Reproducible random seed.

    Returns
    -------
    union_graph, planes
        The union graph has degree k*q at every vertex. Every plane is a
        connected simple q-regular graph and plane edge sets are pairwise
        disjoint.

    Notes
    -----
    For even q, each plane is a union of q/2 edge-disjoint Hamiltonian cycles.
    For odd q, n must be even; each plane is a union of (q-1)/2 Hamiltonian
    cycles and one perfect matching. The cycles and matchings are selected
    from a randomly relabelled Walecki decomposition. This sampler is
    deliberately transparent and reproducible, but it does NOT sample uniformly from all q-regular
    connected graphs. That sampling bias must be acknowledged in the paper.
    """
    if n < 4:
        raise ValueError("Use at least 4 switches for PFJ generation.")
    if k < 1:
        raise ValueError("k must be at least 1.")
    if q < 3:
        raise ValueError("q must be >= 3 for the expander-oriented experiment.")
    d = k * q
    if d >= n:
        raise ValueError(f"A simple d-regular graph requires d < n; got d={d}, n={n}.")
    if (n * d) % 2:
        raise ValueError(f"The handshaking condition n*d even is violated: {n}*{d}.")
    if q % 2 == 1 and n % 2 == 1:
        raise ValueError("Odd q requires an even number of vertices for a q-regular graph.")
    rng = random.Random(seed)
    planes = [nx.Graph() for _ in range(k)]
    for plane in planes:
        plane.add_nodes_from(range(n))

    available_cycles, base_matching = _walecki_decomposition(n, rng)
    cycles_per_plane = q // 2 if q % 2 == 0 else (q - 1) // 2
    required_cycles = k * cycles_per_plane
    if required_cycles > len(available_cycles):
        raise ValueError(
            f"Requested {required_cycles} edge-disjoint Hamiltonian cycles, "
            f"but Walecki decomposition provides {len(available_cycles)} for N={n}."
        )
    selected_cycle_ids = rng.sample(range(len(available_cycles)), required_cycles)
    selected_cycle_id_set = set(selected_cycle_ids)
    selected_cycles = [available_cycles[idx] for idx in selected_cycle_ids]
    unused_cycles = [
        cycle for idx, cycle in enumerate(available_cycles) if idx not in selected_cycle_id_set
    ]

    used: set[Edge] = set()
    cycle_index = 0
    # Every plane receives at least one Hamiltonian cycle as a connected
    # backbone. Selected cycles are pairwise edge-disjoint by Walecki's theorem.
    for plane_id, plane in enumerate(planes):
        for _ in range(cycles_per_plane):
            cycle = selected_cycles[cycle_index]
            cycle_index += 1
            if set(cycle) & used:
                raise AssertionError("Selected Walecki cycles are not edge-disjoint.")
            plane.add_edges_from(cycle, plane=plane_id, primitive="walecki_hamiltonian_cycle")
            used.update(cycle)

    # For odd q, we need K edge-disjoint perfect matchings. The Walecki
    # decomposition supplies one base 1-factor plus two alternating 1-factors
    # from each unused Hamiltonian cycle. The inequality d=Kq<n guarantees
    # that there are at least K such matchings.
    if q % 2 == 1:
        if base_matching is None:
            raise AssertionError("Odd q requires the even-N Walecki 1-factor.")
        matching_candidates: list[list[Edge]] = [base_matching]
        for cycle in unused_cycles:
            matching_candidates.extend(_alternating_matchings(cycle, n))
        if len(matching_candidates) < k:
            raise AssertionError(
                f"Only {len(matching_candidates)} disjoint matchings available; {k} required."
            )
        selected_matchings = rng.sample(matching_candidates, k)
        for plane_id, matching in enumerate(selected_matchings):
            if set(matching) & used:
                raise AssertionError("Selected perfect matching overlaps a selected cycle.")
            planes[plane_id].add_edges_from(matching, plane=plane_id, primitive="perfect_matching")
            used.update(matching)

    union_graph = nx.Graph()
    union_graph.add_nodes_from(range(n))
    for plane_id, plane in enumerate(planes):
        for u, v, data in plane.edges(data=True):
            if union_graph.has_edge(u, v):
                raise AssertionError(f"Factor overlap detected at edge {(u, v)}.")
            union_graph.add_edge(u, v, plane=plane_id, primitive=data["primitive"])

    # Structural assertions are part of the generator contract.
    expected_degree = d
    if any(degree != expected_degree for _, degree in union_graph.degree()):
        raise AssertionError("The PFJ union is not d-regular.")
    for plane_id, plane in enumerate(planes):
        if any(degree != q for _, degree in plane.degree()):
            raise AssertionError(f"Plane {plane_id} is not q-regular.")
        if not nx.is_connected(plane):
            raise AssertionError(f"Plane {plane_id} is unexpectedly disconnected.")

    union_graph.graph.update({"model": "PFJ", "n": n, "k": k, "q": q, "d": d, "seed": seed})
    for plane_id, plane in enumerate(planes):
        plane.graph.update({"model": "PFJ_plane", "plane_id": plane_id, "n": n, "q": q, "seed": seed})

    return union_graph, planes


def generate_conventional_rrg(
    n: int,
    d: int,
    seed: int,
    max_connected_attempts: int = 1_000,
) -> nx.Graph:
    """Generate a connected conventional random d-regular Jellyfish graph.

    Disconnected samples are rejected, so the baseline is a random d-regular
    graph conditioned on connectivity (up to the finite rejection cap).
    """
    if n < 4:
        raise ValueError("Use at least 4 switches for RRG generation.")
    if d < 1 or d >= n:
        raise ValueError("Require 1 <= d < n for a simple d-regular graph.")
    if (n * d) % 2:
        raise ValueError("The handshaking condition n*d even is required.")
    if max_connected_attempts < 1:
        raise ValueError("max_connected_attempts must be positive.")

    seed_rng = random.Random(seed)
    for _ in range(max_connected_attempts):
        candidate_seed = seed_rng.randrange(0, 2**32)
        graph = nx.random_regular_graph(d, n, seed=candidate_seed)
        if nx.is_connected(graph):
            graph.graph.update({"model": "RRG", "n": n, "d": d, "seed": seed})
            return graph

    raise RuntimeError(
        f"Could not sample a connected {d}-regular graph on {n} vertices "
        f"after {max_connected_attempts:,} attempts."
    )


def verify_factorization(union_graph: nx.Graph, planes: Iterable[nx.Graph], q: int) -> dict:
    """Return a compact structural validation report; raise on violations."""
    planes = list(planes)
    k = len(planes)
    if not planes:
        raise ValueError("At least one plane is required.")
    n = union_graph.number_of_nodes()
    expected_nodes = set(union_graph.nodes())
    seen_edges: set[Edge] = set()

    for idx, plane in enumerate(planes):
        if set(plane.nodes()) != expected_nodes:
            raise AssertionError(f"Plane {idx} does not span the union vertex set.")
        if not nx.is_connected(plane):
            raise AssertionError(f"Plane {idx} is disconnected.")
        if any(deg != q for _, deg in plane.degree()):
            raise AssertionError(f"Plane {idx} is not q-regular.")
        plane_edges = {canonical_edge(u, v) for u, v in plane.edges()}
        overlap = seen_edges & plane_edges
        if overlap:
            raise AssertionError(f"Plane {idx} overlaps previous factors: {next(iter(overlap))}.")
        seen_edges.update(plane_edges)

    union_edges = {canonical_edge(u, v) for u, v in union_graph.edges()}
    if union_edges != seen_edges:
        raise AssertionError("The union graph does not equal the union of factor edge sets.")
    if any(deg != k * q for _, deg in union_graph.degree()):
        raise AssertionError("The union graph is not (k*q)-regular.")

    return {
        "n": n,
        "k": k,
        "q": q,
        "d": k * q,
        "union_edges": len(union_edges),
        "factors_connected": True,
        "factors_edge_disjoint": True,
        "union_regular": True,
    }


# Backward-compatible name for the original Walecki construction.
generate_pfj = generate_walecki_pfj


def _sample_connected_random_regular(
    n: int,
    degree: int,
    rng: random.Random,
    *,
    max_attempts: int,
) -> tuple[nx.Graph, int, int]:
    """Rejection-sample a connected random regular graph.

    Returns (graph, attempts, disconnected_rejections). The underlying
    NetworkX sampler is used as the proposal distribution. We make no claim
    that it is a mathematically exact uniform sampler over every labelled
    simple regular graph implementation/version.
    """
    disconnected_rejections = 0
    for attempt in range(1, max_attempts + 1):
        candidate_seed = rng.randrange(0, 2**32)
        candidate = nx.random_regular_graph(degree, n, seed=candidate_seed)
        if nx.is_connected(candidate):
            return candidate, attempt, disconnected_rejections
        disconnected_rejections += 1
    raise RuntimeError(
        f"Could not sample a connected {degree}-regular graph on {n} vertices "
        f"within {max_attempts} proposals."
    )


def generate_random_disjoint_factor_pfj(
    n: int,
    k: int,
    q: int,
    seed: int,
    *,
    max_attempts_per_factor: int = 100_000,
) -> tuple[nx.Graph, list[nx.Graph], dict]:
    """Generate PFJ by sequentially sampling independent random q-regular factors.

    Each plane is proposed using NetworkX's random_regular_graph sampler and
    accepted only if it is connected and has no edge in common with previously
    accepted planes. This is sequential rejection sampling; accepted factors
    are therefore conditionally dependent because of the edge-disjointness
    constraint. It is deliberately distinct from the Walecki construction.

    Returns (union_graph, planes, sampling_stats).
    """
    if n < 4:
        raise ValueError("Use at least 4 switches for PFJ generation.")
    if k < 1:
        raise ValueError("k must be >= 1.")
    if q < 3:
        raise ValueError("q must be >= 3 for the expander-oriented experiment.")
    d = k * q
    if d >= n:
        raise ValueError(f"A simple d-regular union requires d < n; got d={d}, n={n}.")
    if (n * q) % 2:
        raise ValueError(f"Each q-regular factor requires n*q even; got {n}*{q}.")
    if (n * d) % 2:
        raise ValueError(f"The union handshaking condition n*d even is violated: {n}*{d}.")
    if max_attempts_per_factor < 1:
        raise ValueError("max_attempts_per_factor must be positive.")

    rng = random.Random(seed)
    planes: list[nx.Graph] = []
    used_edges: set[Edge] = set()
    attempts_per_plane: list[int] = []
    disconnected_rejections_per_plane: list[int] = []
    overlap_rejections_per_plane: list[int] = []

    for plane_id in range(k):
        accepted: nx.Graph | None = None
        attempts = 0
        disconnected_rejections = 0
        overlap_rejections = 0

        while attempts < max_attempts_per_factor:
            remaining = max_attempts_per_factor - attempts
            candidate, used_attempts, disconnected_rejections_now = (
                _sample_connected_random_regular(
                    n,
                    q,
                    rng,
                    max_attempts=remaining,
                )
            )
            attempts += used_attempts
            disconnected_rejections += disconnected_rejections_now
            candidate_edges = {canonical_edge(u, v) for u, v in candidate.edges()}
            overlap = candidate_edges & used_edges
            if overlap:
                overlap_rejections += 1
                continue

            accepted = nx.Graph()
            accepted.add_nodes_from(range(n))
            accepted.add_edges_from(candidate_edges, plane=plane_id, primitive="independent_rrg")
            accepted.graph.update(
                {
                    "model": "PFJ_random_factor",
                    "plane_id": plane_id,
                    "n": n,
                    "q": q,
                    "seed": seed,
                }
            )
            used_edges.update(candidate_edges)
            break

        if accepted is None:
            raise RuntimeError(
                f"Could not find an edge-disjoint connected factor for plane {plane_id} "
                f"(N={n}, q={q}) after {attempts} proposals; overlap rejections="
                f"{overlap_rejections}. Increase --max-factor-attempts or revise (N,K,q)."
            )

        planes.append(accepted)
        attempts_per_plane.append(attempts)
        disconnected_rejections_per_plane.append(disconnected_rejections)
        overlap_rejections_per_plane.append(overlap_rejections)

    union_graph = nx.Graph()
    union_graph.add_nodes_from(range(n))
    for plane_id, plane in enumerate(planes):
        for u, v in plane.edges():
            if union_graph.has_edge(u, v):
                raise AssertionError(f"Factor overlap detected at edge {(u, v)}.")
            union_graph.add_edge(u, v, plane=plane_id, primitive="independent_rrg")

    if any(degree != d for _, degree in union_graph.degree()):
        raise AssertionError("The random-factor PFJ union is not d-regular.")
    for plane_id, plane in enumerate(planes):
        if any(degree != q for _, degree in plane.degree()):
            raise AssertionError(f"Random factor {plane_id} is not q-regular.")
        if not nx.is_connected(plane):
            raise AssertionError(f"Random factor {plane_id} is disconnected.")

    union_graph.graph.update(
        {
            "model": "PFJ_random_factors",
            "n": n,
            "k": k,
            "q": q,
            "d": d,
            "seed": seed,
        }
    )
    stats = {
        "sampler": "sequential_rejection_of_connected_random_regular_factors",
        "attempts_per_plane": attempts_per_plane,
        "total_factor_proposals": sum(attempts_per_plane),
        "disconnected_rejections_per_plane": disconnected_rejections_per_plane,
        "edge_overlap_rejections_per_plane": overlap_rejections_per_plane,
        "max_attempts_per_factor": max_attempts_per_factor,
        "accepted_factor_proposals": k,
    }
    return union_graph, planes, stats

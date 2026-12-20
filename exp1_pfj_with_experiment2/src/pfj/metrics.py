"""Topology metrics for Experiment 1.

Exact invariants are reported separately from heuristic/sample-based metrics.
Bisection is the best result over several Kernighan--Lin restarts, not an exact
minimum-bisection solution. Sampled diameter is a lower bound on the true
 diameter. These distinctions are written into the run manifest as well.
"""

from __future__ import annotations

import random
import time
from typing import Any

import networkx as nx
import numpy as np
from scipy.sparse.linalg import eigsh


def _spectral_gap_normalized(G: nx.Graph) -> float | None:
    """Return lambda_2 of the normalized Laplacian, or None if disconnected."""
    if not nx.is_connected(G):
        return 0.0
    n = G.number_of_nodes()
    if n <= 3:
        values = np.linalg.eigvalsh(nx.normalized_laplacian_matrix(G).toarray())
        return float(sorted(values)[1])
    laplacian = nx.normalized_laplacian_matrix(G).astype(float)
    values = eigsh(
        laplacian,
        k=2,
        which="SM",
        return_eigenvectors=False,
        tol=1e-7,
        maxiter=max(5_000, 20 * n),
    )
    values.sort()
    return float(max(0.0, values[1]))


def _sampled_distance_metrics(
    G: nx.Graph,
    *,
    seed: int,
    source_samples: int,
    exact_diameter_limit: int,
) -> dict[str, float | int | None]:
    n = G.number_of_nodes()
    if not nx.is_connected(G):
        return {
            "avg_shortest_path_sampled": None,
            "diameter_exact": None,
            "diameter_sampled_lower_bound": None,
            "distance_sources_sampled": 0,
        }

    rng = random.Random(seed)
    nodes = list(G.nodes())
    sample_size = min(n, max(1, source_samples))
    sampled_sources = nodes if sample_size == n else rng.sample(nodes, sample_size)
    per_source_means: list[float] = []
    sampled_eccentricities: list[int] = []

    for source in sampled_sources:
        distances = nx.single_source_shortest_path_length(G, source)
        if len(distances) != n:
            raise AssertionError("Connected graph unexpectedly has unreachable vertices.")
        per_source_means.append(sum(distances.values()) / (n - 1))
        sampled_eccentricities.append(max(distances.values()))

    exact_diameter = int(nx.diameter(G)) if n <= exact_diameter_limit else None
    return {
        "avg_shortest_path_sampled": float(np.mean(per_source_means)),
        "diameter_exact": exact_diameter,
        "diameter_sampled_lower_bound": int(max(sampled_eccentricities)),
        "distance_sources_sampled": len(sampled_sources),
    }


def _bisection_metrics(
    G: nx.Graph,
    *,
    seed: int,
    restarts: int,
) -> dict[str, float | int | None]:
    """Return the best Kernighan--Lin bisection over independent restarts."""
    if not nx.is_connected(G):
        return {
            "bisection_cut_edges_heuristic": None,
            "bisection_edges_per_vertex": None,
            "bisection_fraction_of_edges": None,
            "bisection_restarts": restarts,
        }

    rng = random.Random(seed)
    best_cut: int | None = None
    best_left_size: int | None = None
    errors: list[str] = []
    for _ in range(restarts):
        try:
            left, right = nx.algorithms.community.kernighan_lin_bisection(
                G,
                max_iter=30,
                seed=rng.randrange(0, 2**32),
            )
            cut = int(nx.cut_size(G, left, right))
            if best_cut is None or cut < best_cut:
                best_cut = cut
                best_left_size = min(len(left), len(right))
        except Exception as exc:  # preserve the failure but continue other restarts
            errors.append(f"{type(exc).__name__}: {exc}")

    if best_cut is None or not best_left_size:
        return {
            "bisection_cut_edges_heuristic": None,
            "bisection_edges_per_vertex": None,
            "bisection_fraction_of_edges": None,
            "bisection_restarts": restarts,
            "bisection_error": "; ".join(errors) if errors else "No successful restart",
        }

    return {
        "bisection_cut_edges_heuristic": best_cut,
        "bisection_edges_per_vertex": float(best_cut / best_left_size),
        "bisection_fraction_of_edges": float(best_cut / G.number_of_edges()),
        "bisection_restarts": restarts,
        "bisection_successful_restarts": restarts - len(errors),
    }


def graph_metrics(
    G: nx.Graph,
    *,
    seed: int,
    source_samples: int = 50,
    exact_diameter_limit: int = 250,
    edge_connectivity_limit: int = 80,
    bisection_restarts: int = 5,
) -> dict[str, Any]:
    """Compute reproducible graph-level metrics with explicit exactness labels."""
    n = G.number_of_nodes()
    m = G.number_of_edges()
    degrees = [degree for _, degree in G.degree()]
    connected = bool(n and nx.is_connected(G))

    result: dict[str, Any] = {
        "nodes": n,
        "edges": m,
        "connected": connected,
        "component_count": nx.number_connected_components(G) if n else 0,
        "regular": len(set(degrees)) <= 1,
        "degree_min": min(degrees) if degrees else None,
        "degree_max": max(degrees) if degrees else None,
        "degree_mean": float(np.mean(degrees)) if degrees else None,
        "degree_std": float(np.std(degrees)) if degrees else None,
        "transitivity": float(nx.transitivity(G)) if m else 0.0,
    }

    result.update(
        _sampled_distance_metrics(
            G,
            seed=seed,
            source_samples=source_samples,
            exact_diameter_limit=exact_diameter_limit,
        )
    )
    result.update(_bisection_metrics(G, seed=seed, restarts=bisection_restarts))
    result["normalized_laplacian_lambda2"] = _spectral_gap_normalized(G)

    if connected and n <= edge_connectivity_limit:
        result["edge_connectivity_exact"] = int(nx.edge_connectivity(G))
    else:
        result["edge_connectivity_exact"] = None

    return result

import networkx as nx
import pytest

from pfj.graphs import (
    generate_conventional_rrg,
    generate_random_disjoint_factor_pfj,
    generate_walecki_pfj,
    verify_factorization,
)


@pytest.mark.parametrize("n,k,q", [(8, 2, 3), (12, 2, 3), (20, 2, 3), (50, 2, 3)])
def test_random_disjoint_factor_pfj_invariants(n, k, q):
    union, planes, stats = generate_random_disjoint_factor_pfj(n, k, q, seed=12345)
    report = verify_factorization(union, planes, q)

    assert report["factors_connected"]
    assert report["factors_edge_disjoint"]
    assert report["union_regular"]
    assert union.number_of_edges() == n * k * q // 2
    assert nx.is_connected(union)
    assert all(nx.is_connected(plane) for plane in planes)
    assert all(set(dict(plane.degree()).values()) == {q} for plane in planes)
    assert set(dict(union.degree()).values()) == {k * q}
    assert len(stats["attempts_per_plane"]) == k
    assert all(attempt >= 1 for attempt in stats["attempts_per_plane"])


@pytest.mark.parametrize("n,k,q", [(8, 2, 3), (12, 2, 3), (24, 2, 3), (50, 2, 3)])
def test_walecki_factorization_invariants(n, k, q):
    union, planes = generate_walecki_pfj(n, k, q, seed=12345)
    report = verify_factorization(union, planes, q)
    assert report["factors_connected"]
    assert report["factors_edge_disjoint"]
    assert report["union_regular"]


def test_conventional_rrg_is_connected_and_regular():
    graph = generate_conventional_rrg(n=50, d=6, seed=77)
    assert nx.is_connected(graph)
    assert set(dict(graph.degree()).values()) == {6}


def test_random_factor_generation_is_reproducible():
    g1, p1, s1 = generate_random_disjoint_factor_pfj(n=40, k=2, q=3, seed=2026)
    g2, p2, s2 = generate_random_disjoint_factor_pfj(n=40, k=2, q=3, seed=2026)
    assert {tuple(sorted(e)) for e in g1.edges()} == {tuple(sorted(e)) for e in g2.edges()}
    assert s1 == s2
    for a, b in zip(p1, p2):
        assert {tuple(sorted(e)) for e in a.edges()} == {tuple(sorted(e)) for e in b.edges()}


def test_random_factor_generation_respects_attempt_limit():
    # This limit is intentionally too small for a deterministic seed that
    # produces an overlap on the second factor.
    with pytest.raises(RuntimeError):
        generate_random_disjoint_factor_pfj(
            n=50, k=2, q=3, seed=1, max_attempts_per_factor=1
        )


def test_odd_q_requires_even_n():
    with pytest.raises(ValueError, match=r"n\*q even"):
        generate_random_disjoint_factor_pfj(n=11, k=2, q=3, seed=1)


def test_invalid_factor_degree_rejected():
    with pytest.raises(ValueError, match="q must be >= 3"):
        generate_random_disjoint_factor_pfj(n=20, k=2, q=2, seed=1)

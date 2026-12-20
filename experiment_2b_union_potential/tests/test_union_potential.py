import networkx as nx

from pfj.graphs import generate_random_disjoint_factor_pfj, verify_factorization
from pfj.mppr import (
    potential_snapshots_from_adjacencies,
    randomized_bfs_tree,
    tree_adjacency,
    graph_adjacency,
    route_by_potential,
    path_edges,
)
from pfj.union_potential import (
    plane_transition_count,
    route_by_union_potential,
    route_plane_sequence,
    union_potential_from_plane_potentials,
)


def _small_instance():
    union, planes, _ = generate_random_disjoint_factor_pfj(
        n=30, k=2, q=3, seed=912345, max_attempts_per_factor=100000
    )
    verify_factorization(union, planes, 3)
    trees_by_plane = []
    for p, plane in enumerate(planes):
        trees = []
        for j, root in enumerate((0, 7, 14, 21)):
            trees.append(randomized_bfs_tree(plane, root=root, seed=1000 + 17*p + j))
        trees_by_plane.append([tree_adjacency(t) for t in trees])
    return union, planes, trees_by_plane


def test_union_potential_is_pointwise_minimum():
    union, planes, trees_by_plane = _small_instance()
    target = 11
    plane_phi = [
        potential_snapshots_from_adjacencies(trees, target, [1, 2, 4])[4]
        for trees in trees_by_plane
    ]
    phi = union_potential_from_plane_potentials(plane_phi)
    for v in range(union.number_of_nodes()):
        assert phi[v] == min(p[v] for p in plane_phi)
    assert phi[target] == 0
    assert all(phi[v] > 0 for v in range(union.number_of_nodes()) if v != target)


def test_union_potential_routes_are_loop_free_for_both_policies():
    union, planes, trees_by_plane = _small_instance()
    union_adj = graph_adjacency(union)
    for target in range(union.number_of_nodes()):
        plane_phi = [
            potential_snapshots_from_adjacencies(trees, target, [1, 2, 4])[4]
            for trees in trees_by_plane
        ]
        phi = union_potential_from_plane_potentials(plane_phi)
        for source in range(union.number_of_nodes()):
            for policy in ("steepest", "flow_hash"):
                for flow_id in range(3):
                    result = route_by_union_potential(
                        union_adj, phi, source, target,
                        tie_seed=777, flow_id=flow_id, policy=policy,
                    )
                    assert result.path[0] == source
                    assert result.path[-1] == target
                    assert len(result.path) == len(set(result.path))
                    assert len(result.path) - 1 <= result.initial_potential
                    assert all(
                        phi[v] < phi[u]
                        for u, v in zip(result.path[:-1], result.path[1:])
                    )
                    assert all(
                        union.has_edge(u, v)
                        for u, v in zip(result.path[:-1], result.path[1:])
                    )


def test_plane_locked_routes_are_edge_disjoint():
    union, planes, trees_by_plane = _small_instance()
    source, target = 2, 26
    paths = []
    for p, plane in enumerate(planes):
        phi = potential_snapshots_from_adjacencies(
            trees_by_plane[p], target, [4]
        )[4]
        path, _ = route_by_potential(
            graph_adjacency(plane), phi, source, target,
            tie_seed=123, plane_id=p,
        )
        assert all(plane.has_edge(u, v) for u, v in zip(path[:-1], path[1:]))
        paths.append(path)
    assert path_edges(paths[0]).isdisjoint(path_edges(paths[1]))


def test_plane_transition_count():
    assert plane_transition_count([]) == 0
    assert plane_transition_count([0]) == 0
    assert plane_transition_count([0, 0, 1, 1, 0]) == 2


def test_cross_plane_labels_cover_union_path():
    union, planes, trees_by_plane = _small_instance()
    edge_to_plane = {}
    for p, plane in enumerate(planes):
        for u, v in plane.edges():
            edge_to_plane[(min(u, v), max(u, v))] = p
    target, source = 4, 25
    plane_phi = [
        potential_snapshots_from_adjacencies(trees, target, [4])[4]
        for trees in trees_by_plane
    ]
    phi = union_potential_from_plane_potentials(plane_phi)
    result = route_by_union_potential(
        graph_adjacency(union), phi, source, target,
        tie_seed=42, flow_id=1, policy="flow_hash",
    )
    labels = route_plane_sequence(result.path, edge_to_plane)
    assert len(labels) == len(result.path) - 1
    assert set(labels).issubset({0, 1})

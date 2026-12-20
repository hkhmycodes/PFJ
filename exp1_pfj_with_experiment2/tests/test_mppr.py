import networkx as nx
import pytest

from pfj.graphs import generate_random_disjoint_factor_pfj
from pfj.mppr import (
    graph_adjacency,
    path_edges,
    potential_snapshots,
    randomized_bfs_tree,
    route_by_potential,
    verify_path_in_plane,
)


def test_randomized_bfs_tree_is_spanning_and_bfs():
    graph = nx.cycle_graph(12)
    graph.add_edges_from([(i, (i + 3) % 12) for i in range(12)])
    root = 4
    tree = randomized_bfs_tree(graph, root=root, seed=123)
    assert nx.is_tree(tree)
    assert tree.number_of_nodes() == graph.number_of_nodes()
    assert tree.number_of_edges() == graph.number_of_nodes() - 1
    tree_dist = nx.single_source_shortest_path_length(tree, root)
    graph_dist = nx.single_source_shortest_path_length(graph, root)
    assert tree_dist == graph_dist


def test_potential_snapshots_are_nested_nonincreasing():
    graph = nx.cycle_graph(16)
    graph.add_edges_from([(i, (i + 5) % 16) for i in range(16)])
    trees = [
        randomized_bfs_tree(graph, root=root, seed=100 + root)
        for root in [0, 3, 6, 9]
    ]
    snapshots = potential_snapshots(trees, target=7, m_values=[1, 2, 4])
    for vertex in graph:
        assert snapshots[2][vertex] <= snapshots[1][vertex]
        assert snapshots[4][vertex] <= snapshots[2][vertex]
    assert snapshots[1][7] == snapshots[2][7] == snapshots[4][7] == 0


@pytest.mark.parametrize("n,k,q", [(20, 2, 3), (50, 2, 3)])
def test_mppr_routes_are_loop_free_and_obey_potential_bound(n, k, q):
    union, planes, _ = generate_random_disjoint_factor_pfj(n, k, q, seed=9876 + n)
    for plane_id, plane in enumerate(planes):
        trees = [
            randomized_bfs_tree(plane, root=root, seed=2000 + plane_id * 100 + idx)
            for idx, root in enumerate(range(8))
        ]
        for target in [0, n // 3, n - 1]:
            snapshots = potential_snapshots(trees, target, [1, 2, 4, 8])
            for m in [1, 2, 4, 8]:
                phi = snapshots[m]
                adjacency = graph_adjacency(plane)
                for source in [1, n // 2, n - 2]:
                    if source == target:
                        continue
                    path, initial = route_by_potential(
                        adjacency,
                        phi,
                        source,
                        target,
                        tie_seed=555,
                        plane_id=plane_id,
                    )
                    assert path[0] == source and path[-1] == target
                    assert len(path) - 1 <= initial
                    assert len(path) == len(set(path))
                    assert verify_path_in_plane(path, plane)
                    assert all(phi[v] < phi[u] for u, v in zip(path[:-1], path[1:]))


def test_routes_from_disjoint_planes_are_edge_disjoint():
    n, k, q = 40, 2, 3
    union, planes, _ = generate_random_disjoint_factor_pfj(n, k, q, seed=7788)
    source, target = 2, 27
    paths = []
    for plane_id, plane in enumerate(planes):
        trees = [
            randomized_bfs_tree(plane, root=root, seed=3000 + plane_id * 50 + idx)
            for idx, root in enumerate(range(4))
        ]
        phi = potential_snapshots(trees, target, [4])[4]
        path, _ = route_by_potential(
            graph_adjacency(plane), phi, source, target,
            tie_seed=999, plane_id=plane_id
        )
        paths.append(path)
    e0, e1 = path_edges(paths[0]), path_edges(paths[1])
    assert e0.isdisjoint(e1)
    assert nx.is_connected(union)

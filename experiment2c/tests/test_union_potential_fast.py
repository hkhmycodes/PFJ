import networkx as nx
from pfj.graphs import generate_random_disjoint_factor_pfj, verify_factorization
from pfj.mppr import graph_adjacency, randomized_bfs_tree, tree_adjacency, potential_snapshots_from_adjacencies
from pfj.union_potential_fast import build_successor_index, route_compiled, route_repulsion_batch


def instance():
    g, planes, _ = generate_random_disjoint_factor_pfj(n=30, k=2, q=3, seed=88123, max_attempts_per_factor=100000)
    verify_factorization(g, planes, 3)
    tree_adjs=[]
    for p, plane in enumerate(planes):
        tree_adjs.append([tree_adjacency(randomized_bfs_tree(plane, root=r, seed=1000+p*10+j))
                          for j,r in enumerate([0,3,7,11])])
    t=12
    per_plane=[potential_snapshots_from_adjacencies(trees,t,[4])[4] for trees in tree_adjs]
    phi=[min(per_plane[i][v] for i in range(2)) for v in range(30)]
    return g,phi


def check(g,phi,path,s,t):
    assert path[0]==s and path[-1]==t
    assert len(path)==len(set(path))
    assert all(g.has_edge(u,v) for u,v in zip(path[:-1],path[1:]))
    assert all(phi[v] < phi[u] for u,v in zip(path[:-1],path[1:]))
    assert len(path)-1 <= phi[s]


def test_compiled_steepest_and_hash_are_loop_free():
    g,phi=instance(); idx=build_successor_index(graph_adjacency(g),phi)
    for policy in ('steepest','flow_hash'):
        for s in range(g.number_of_nodes()):
            r=route_compiled(idx,phi,s,12,tie_seed=19,flow_id=2,policy=policy)
            check(g,phi,r.path,s,12)


def test_every_non_target_has_a_compiled_successor():
    g,phi=instance(); idx=build_successor_index(graph_adjacency(g),phi)
    assert all(idx.all_descending[v] for v in range(g.number_of_nodes()) if v!=12)
    assert not idx.all_descending[12]


def test_edge_repulsion_batch_is_loop_free():
    g,phi=instance(); idx=build_successor_index(graph_adjacency(g),phi)
    routes=route_repulsion_batch(idx,phi,3,12,tie_seed=19,flow_count=4,penalty=1.5)
    assert len(routes)==4
    for r in routes: check(g,phi,r.path,3,12)


def test_zero_penalty_matches_steepest_for_first_route():
    g,phi=instance(); idx=build_successor_index(graph_adjacency(g),phi)
    r0=route_repulsion_batch(idx,phi,3,12,tie_seed=19,flow_count=1,penalty=0.0)[0]
    r1=route_compiled(idx,phi,3,12,tie_seed=19,flow_id=0,policy='steepest')
    assert r0.path == r1.path


def test_plane_indexed_union_routes_use_union_edges_but_decrease_fixed_plane_potential():
    g, planes, _ = generate_random_disjoint_factor_pfj(n=30, k=2, q=3, seed=88123, max_attempts_per_factor=100000)
    union_adj = graph_adjacency(g)
    t = 12
    for pid, plane in enumerate(planes):
        trees = [tree_adjacency(randomized_bfs_tree(plane, root=r, seed=2000+pid*20+j))
                 for j, r in enumerate([0, 3, 7, 11])]
        phi = potential_snapshots_from_adjacencies(trees, t, [4])[4]
        idx = build_successor_index(union_adj, phi)
        for s in range(30):
            r = route_compiled(idx, phi, s, t, tie_seed=91, flow_id=pid, policy="flow_hash")
            check(g, phi, r.path, s, t)


def test_plane_indexed_repulsion_batch_is_loop_free_for_each_plane_potential():
    g, planes, _ = generate_random_disjoint_factor_pfj(n=30, k=2, q=3, seed=88123, max_attempts_per_factor=100000)
    union_adj = graph_adjacency(g)
    t = 12
    phis=[]; indexes=[]
    for pid, plane in enumerate(planes):
        trees = [tree_adjacency(randomized_bfs_tree(plane, root=r, seed=3000+pid*20+j))
                 for j,r in enumerate([0, 3, 7, 11])]
        phi = potential_snapshots_from_adjacencies(trees, t, [4])[4]
        phis.append(phi); indexes.append(build_successor_index(union_adj, phi))
    from pfj.union_potential_fast import route_plane_indexed_repulsion_batch
    routes=route_plane_indexed_repulsion_batch(indexes,phis,source=3,target=t,tie_seed=8,flow_count=2,penalty=4.0)
    assert len(routes)==2
    for pid,route in enumerate(routes):
        check(g,phis[pid],route.path,3,t)


def test_destination_rooted_potential_arborescences_are_valid_and_plane_edge_aware():
    from pfj.union_potential_fast import build_potential_arborescences, route_via_arborescence
    g, planes, _ = generate_random_disjoint_factor_pfj(n=30, k=2, q=3, seed=88123, max_attempts_per_factor=100000)
    union_adj = graph_adjacency(g)
    t = 12
    phis=[]
    for pid, plane in enumerate(planes):
        trees = [tree_adjacency(randomized_bfs_tree(plane, root=r, seed=4000+pid*20+j))
                 for j,r in enumerate([0, 3, 7, 11])]
        phis.append(potential_snapshots_from_adjacencies(trees, t, [4])[4])
    arbs=build_potential_arborescences(union_adj,phis,t,tie_seed=99,edge_penalty=4.0)
    assert len(arbs)==2
    for pid,arb in enumerate(arbs):
        for source in range(30):
            path=route_via_arborescence(arb,source)
            check(g,phis[pid],path,source,t)


def test_strict_avoid_used_arborescences_preserve_descent_and_report_reuse():
    from pfj.union_potential_fast import build_potential_arborescences, route_via_arborescence
    g, planes, _ = generate_random_disjoint_factor_pfj(n=30, k=2, q=3, seed=88123, max_attempts_per_factor=100000)
    union_adj = graph_adjacency(g)
    t = 12
    phis=[]
    for pid, plane in enumerate(planes):
        trees = [tree_adjacency(randomized_bfs_tree(plane, root=r, seed=5000+pid*20+j))
                 for j,r in enumerate([0, 3, 7, 11])]
        phis.append(potential_snapshots_from_adjacencies(trees, t, [4])[4])
    arbs = build_potential_arborescences(union_adj, phis, t, tie_seed=77, strict_avoid_used=True)
    for pid, arb in enumerate(arbs):
        for source in range(30):
            check(g, phis[pid], route_via_arborescence(arb, source), source, t)
    assert arbs[0].reused_edges == frozenset()
    assert arbs[0].fallback_nodes == 0


def test_multiple_route_class_arborescences_are_loop_free_and_cycle_plane_potentials():
    from pfj.union_potential_fast import build_potential_arborescences, route_via_arborescence
    g, planes, _ = generate_random_disjoint_factor_pfj(n=30, k=2, q=3, seed=99123, max_attempts_per_factor=100000)
    union_adj = graph_adjacency(g)
    t = 17
    phis=[]
    for pid, plane in enumerate(planes):
        trees = [tree_adjacency(randomized_bfs_tree(plane, root=r, seed=6000+pid*20+j))
                 for j,r in enumerate([0, 3, 7, 11])]
        phis.append(potential_snapshots_from_adjacencies(trees, t, [4])[4])
    arbs = build_potential_arborescences(
        union_adj, phis, t, tie_seed=123, edge_penalty=6.0, class_count=4
    )
    assert [arb.plane_id for arb in arbs] == [0, 1, 0, 1]
    assert [arb.route_class for arb in arbs] == [0, 1, 2, 3]
    for arb in arbs:
        for source in range(30):
            path = route_via_arborescence(arb, source)
            check(g, phis[arb.plane_id], path, source, t)

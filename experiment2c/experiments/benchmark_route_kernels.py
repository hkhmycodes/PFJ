#!/usr/bin/env python3
"""Compare the legacy Python router with compiled successor-list routing.

This is a software microbenchmark, not a network-performance experiment.
It measures route-decision time after topology, trees and potentials exist.
"""
from __future__ import annotations
import argparse, json, random, statistics, sys, time
from pathlib import Path
import networkx as nx
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from pfj.graphs import generate_random_disjoint_factor_pfj
from pfj.mppr import (graph_adjacency, randomized_bfs_tree, tree_adjacency,
                      potential_snapshots_from_adjacencies, stable_priority)
from pfj.union_potential import route_by_union_potential, union_potential_from_plane_potentials
from pfj.union_potential_fast import build_successor_index, route_compiled, route_repulsion_batch

def seed(master,n,trial,offset): return (master+n*1_000_003+trial*10_007+offset)%(2**32-1)
def main():
 p=argparse.ArgumentParser()
 p.add_argument('--n',type=int,default=500); p.add_argument('--degree',type=int,default=6)
 p.add_argument('--planes',type=int,default=2); p.add_argument('--m',type=int,default=8)
 p.add_argument('--sources',type=int,default=20); p.add_argument('--destinations',type=int,default=100)
 p.add_argument('--flows',type=int,default=2); p.add_argument('--seed',type=int,default=20261217)
 p.add_argument('--out',default='results/kernel_benchmark.json')
 a=p.parse_args(); q=a.degree//a.planes
 pfj_seed=seed(a.seed,a.n,0,303); source_seed=seed(a.seed,a.n,0,404); target_seed=seed(a.seed,a.n,0,405)
 G,planes,_=generate_random_disjoint_factor_pfj(n=a.n,k=a.planes,q=q,seed=pfj_seed,max_attempts_per_factor=100000)
 ss=random.Random(source_seed).sample(range(a.n),min(a.sources,a.n)); tt=random.Random(target_seed).sample(range(a.n),min(a.destinations,a.n))
 tree_adjs=[]
 for pid,pl in enumerate(planes):
  base=seed(a.seed,a.n,0,50501+pid*1009); rng=random.Random(base); roots=list(range(a.n)); rng.shuffle(roots); arr=[]
  for j in range(a.m):
   r=roots[j]; ts=stable_priority(base,pid,j,r)%(2**32-1)
   arr.append(tree_adjacency(randomized_bfs_tree(pl,root=r,seed=ts)))
  tree_adjs.append(arr)
 adj=graph_adjacency(G)
 old_time=fast_time=rep_time=idx_time=pot_time=0.0
 old_routes=fast_routes=rep_routes=0
 lengths={'legacy_flow_hash':[],'compiled_flow_hash':[],'edge_repulsion':[]}
 overlap={'legacy_flow_hash':[],'compiled_flow_hash':[],'edge_repulsion':[]}
 for t in tt:
  t0=time.perf_counter()
  pphis=[potential_snapshots_from_adjacencies(trees,t,[a.m])[a.m] for trees in tree_adjs]
  phi=union_potential_from_plane_potentials(pphis)
  pot_time+=time.perf_counter()-t0
  t0=time.perf_counter(); idx=build_successor_index(adj,phi); idx_time+=time.perf_counter()-t0
  for s in ss:
   if s==t: continue
   # Legacy baseline (same policy logic as the earlier implementation).
   t0=time.perf_counter(); old=[]
   for f in range(a.flows):
    old.append(route_by_union_potential(adj,phi,s,t,tie_seed=pfj_seed,flow_id=f,policy='flow_hash').path)
   old_time+=time.perf_counter()-t0; old_routes+=len(old)
   t0=time.perf_counter(); comp=[]
   for f in range(a.flows):
    comp.append(route_compiled(idx,phi,s,t,tie_seed=pfj_seed,flow_id=f,policy='flow_hash').path)
   fast_time+=time.perf_counter()-t0; fast_routes+=len(comp)
   t0=time.perf_counter(); rep=[list(r.path) for r in route_repulsion_batch(idx,phi,s,t,tie_seed=pfj_seed,flow_count=a.flows,penalty=1.5)]
   rep_time+=time.perf_counter()-t0; rep_routes+=len(rep)
   for name,paths in [('legacy_flow_hash',old),('compiled_flow_hash',comp),('edge_repulsion',rep)]:
    lengths[name].extend(len(x)-1 for x in paths)
    if len(paths)>=2:
     e0={(min(u,v),max(u,v)) for u,v in zip(paths[0][:-1],paths[0][1:])}
     e1={(min(u,v),max(u,v)) for u,v in zip(paths[1][:-1],paths[1][1:])}
     inter=len(e0&e1); uni=len(e0|e1)
     overlap[name].append(inter/uni if uni else 0.0)
 out={
  'parameters':vars(a),'software':{'python':sys.version.split()[0],'networkx':nx.__version__,'numpy':np.__version__},
  'seconds':{'potential_precompute':pot_time,'successor_index_build':idx_time,'legacy_flow_hash_routes':old_time,'compiled_flow_hash_routes':fast_time,'edge_repulsion_routes':rep_time},
  'routes':{'legacy':old_routes,'compiled':fast_routes,'edge_repulsion':rep_routes},
  'speedup_compiled_vs_legacy':old_time/fast_time if fast_time else None,
  'mean_route_hops':{k:statistics.fmean(v) for k,v in lengths.items()},
  'mean_pair_edge_jaccard':{k:statistics.fmean(v) for k,v in overlap.items()},
  'note':'Software microbenchmark only; excludes Mininet, control-plane message transport and packet I/O.'}
 outpath=Path(a.out); outpath.parent.mkdir(parents=True,exist_ok=True); outpath.write_text(json.dumps(out,indent=2),encoding='utf-8')
 print(json.dumps(out,indent=2))
if __name__=='__main__': main()

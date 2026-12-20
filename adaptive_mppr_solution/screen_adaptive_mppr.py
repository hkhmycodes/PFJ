#!/usr/bin/env python3
"""Graph-level randomized traffic screen for LA-SPF-MPPR.

Reads the archived Mininet topology/manifest from input/, regenerates and
verifies the exact union graph, then compares shortest path, ECMP cyclic,
original MPPR cyclic, and LA-SPF-MPPR on 500 random six-flow node-disjoint
traffic matrices. This is route-load screening, not packet-level throughput.
"""
from __future__ import annotations
import argparse, csv, json, random, statistics, sys
from collections import Counter
from pathlib import Path
import networkx as nx

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from adaptive_mppr import build_la_spf_mppr_routes, select_flow_classes_greedy, evaluate_assignment


def read_csv(path):
    with path.open(newline='',encoding='utf-8') as f:return list(csv.DictReader(f))

def write_csv(path,rows):
    if not rows:return
    fields=[]
    for row in rows:
        for k in row:
            if k not in fields:fields.append(k)
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--input',default=str(HERE/'input'))
    ap.add_argument('--out',default=str(HERE/'screen_results'))
    ap.add_argument('--trials',type=int,default=500)
    ap.add_argument('--flows',type=int,default=6)
    ap.add_argument('--demand-mbps',type=float,default=90.0)
    ap.add_argument('--capacity-mbps',type=float,default=100.0)
    ap.add_argument('--epsilon',type=float,default=1.5)
    ap.add_argument('--stretch-cap',type=float,default=1.25)
    ap.add_argument('--seed',type=int,default=920261220)
    args=ap.parse_args()
    inp=Path(args.input);out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(inp.resolve()))
    import mppr_mininet_experiment as exp
    manifest=json.loads((inp/'manifest.json').read_text());saved=json.loads((inp/'topology.json').read_text())
    p=manifest['parameters'];n=int(p['switches']);classes=int(p['classes']);
    graph,planes,attempts=exp.generate_factorized_graph(n,int(p['degree_per_plane']),int(p['planes']),int(p['seed']))
    saved_edges={tuple(e) for e in saved['edges']}
    generated={exp.norm_edge(u,v) for u,v in graph.edges()}
    if generated!=saved_edges:
        raise SystemExit('Regenerated graph differs from archived topology.json. Use the manifest NetworkX version and rerun.')
    shortest=exp.build_shortest_path_routes(graph,1,int(p['seed'])+11)
    ecmp=exp.build_shortest_path_routes(graph,classes,int(p['seed'])+23)
    current=exp.build_mppr_routes(graph,planes,classes,int(p['trees_per_plane']),int(p['seed'])+37)
    adaptive=build_la_spf_mppr_routes(graph,planes,classes,args.epsilon,int(p['seed'])+11)
    exp.validate_routes(graph,adaptive,'la_spf_mppr')

    rng=random.Random(args.seed);run_rows=[]
    for trial in range(args.trials):
        nodes=list(range(n));rng.shuffle(nodes)
        flows=[(nodes[2*i],nodes[2*i+1]) for i in range(args.flows)]
        cyclic=[(i+trial)%classes for i in range(args.flows)]
        assignments={
            'shortest':(shortest,[0]*args.flows),
            'ecmp_cyclic':(ecmp,cyclic),
            'current_mppr_cyclic':(current,cyclic),
        }
        selected,trace=select_flow_classes_greedy(
            graph,adaptive,flows,[args.demand_mbps]*args.flows,
            args.capacity_mbps,args.stretch_cap)
        assignments['la_spf_mppr']=(adaptive,selected)
        for name,(routes,classes_sel) in assignments.items():
            metrics=evaluate_assignment(graph,routes,flows,classes_sel,
                [args.demand_mbps]*args.flows,args.capacity_mbps)
            run_rows.append({
                'trial':trial,'algorithm':name,
                'classes':'-'.join(map(str,classes_sel)),
                'max_directed_link_utilization':metrics['max_directed_link_utilization'],
                'over_capacity_directed_links':metrics['over_capacity_directed_links'],
                'sum_squared_directed_utilization':metrics['sum_squared_directed_utilization'],
                'total_hops':metrics['total_hops'],'mean_stretch':metrics['mean_stretch'],
            })
    write_csv(out/'random_traffic_runs.csv',run_rows)
    summary=[]
    for name in ['shortest','ecmp_cyclic','current_mppr_cyclic','la_spf_mppr']:
        rr=[x for x in run_rows if x['algorithm']==name]
        summary.append({
            'algorithm':name,'trials':len(rr),
            'mean_max_directed_utilization':statistics.mean(x['max_directed_link_utilization'] for x in rr),
            'workloads_with_any_overloaded_directed_link_pct':100*sum(x['max_directed_link_utilization']>1 for x in rr)/len(rr),
            'mean_over_capacity_directed_links':statistics.mean(x['over_capacity_directed_links'] for x in rr),
            'mean_sum_squared_directed_utilization':statistics.mean(x['sum_squared_directed_utilization'] for x in rr),
            'mean_total_hops':statistics.mean(x['total_hops'] for x in rr),
            'mean_stretch':statistics.mean(x['mean_stretch'] for x in rr),
            'flows_assigned_to_nonprimary_classes':sum(sum(int(c)>0 for c in x['classes'].split('-')) for x in rr),
            'workloads_using_any_nonprimary_class_pct':100*sum(any(int(c)>0 for c in x['classes'].split('-')) for x in rr)/len(rr),
        })
    write_csv(out/'random_traffic_summary.csv',summary)

    # Backup coverage under a single failure on the primary shortest path.
    cases=covered=covered_cap=disjoint_pairs=0;backup_stretches=[]
    for s in graph:
        for t in graph:
            if s==t:continue
            primary=exp.extract_path(adaptive,s,t,0)
            primary_edges=set(zip(primary,primary[1:]))
            alternatives=[exp.extract_path(adaptive,s,t,c) for c in range(1,classes)]
            if any(set(zip(path,path[1:])).isdisjoint(primary_edges) for path in alternatives):
                disjoint_pairs+=1
            for failed_edge in zip(primary,primary[1:]):
                cases+=1
                candidates=[path for path in alternatives if failed_edge not in zip(path,path[1:])]
                if candidates:
                    covered+=1
                    best=min(candidates,key=lambda path:len(path))
                    stretch=(len(best)-1)/(len(primary)-1)
                    backup_stretches.append(stretch)
                    if stretch<=args.stretch_cap+1e-12:covered_cap+=1
    backup=[{
        'source_destination_pairs':n*(n-1),
        'primary_path_edge_failure_cases':cases,
        'cases_with_any_precomputed_alternative':covered,
        'single_primary_edge_failure_coverage_pct':100*covered/cases,
        'coverage_within_stretch_cap_pct':100*covered_cap/cases,
        'pairs_with_fully_edge_disjoint_backup_pct':100*disjoint_pairs/(n*(n-1)),
        'mean_best_backup_stretch_when_available':statistics.mean(backup_stretches),
        'stretch_cap':args.stretch_cap,'epsilon':args.epsilon,
    }]
    write_csv(out/'single_edge_backup_coverage.csv',backup)
    (out/'screen_manifest.json').write_text(json.dumps({
        'topology_nodes':n,'topology_edges':graph.number_of_edges(),'topology_seed':p['seed'],
        'networkx_version':nx.__version__,'trials':args.trials,'flows_per_trial':args.flows,
        'traffic_seed':args.seed,'demand_mbps':args.demand_mbps,
        'capacity_mbps':args.capacity_mbps,'epsilon':args.epsilon,
        'stretch_cap':args.stretch_cap,'factor_attempts':attempts,
        'interpretation':'Graph-level route-load screen only; not Mininet throughput evidence.'
    },indent=2))
    print('Verified topology:',n,'nodes,',graph.number_of_edges(),'edges; factors',attempts)
    for row in summary:print(row)
    print('Backup:',backup[0])
    print('Wrote results to',out)

if __name__=='__main__':main()

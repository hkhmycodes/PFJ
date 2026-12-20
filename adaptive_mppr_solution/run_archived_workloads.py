#!/usr/bin/env python3
"""Apply LA-SPF-MPPR to the six-flow batches in the archived Mininet run."""
import argparse,csv,json,sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from adaptive_mppr import build_la_spf_mppr_routes,select_flow_classes_greedy,extract_path

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--input',default=str(HERE/'input'));ap.add_argument('--epsilon',type=float,default=1.5);ap.add_argument('--stretch-cap',type=float,default=1.25);ap.add_argument('--demand-mbps',type=float,default=90.0);ap.add_argument('--capacity-mbps',type=float,default=100.0);ap.add_argument('--out',default=str(HERE/'archived_assignment_results.csv'));a=ap.parse_args()
 inp=Path(a.input);sys.path.insert(0,str(inp.resolve()));import mppr_mininet_experiment as exp
 from adaptive_mppr import evaluate_assignment
 manifest=json.loads((inp/'manifest.json').read_text());p=manifest['parameters'];g,planes,_=exp.generate_factorized_graph(int(p['switches']),int(p['degree_per_plane']),int(p['planes']),int(p['seed']))
 topo=json.loads((inp/'topology.json').read_text());assert {exp.norm_edge(*e) for e in topo['edges']}=={exp.norm_edge(u,v) for u,v in g.edges()}
 routes=build_la_spf_mppr_routes(g,planes,int(p['classes']),a.epsilon,int(p['seed'])+11)
 rows=list(csv.DictReader((inp/'flow_results.csv').open()));mppr=[r for r in rows if r['policy']=='mppr4'];out=[]
 for rep in sorted({int(x['repeat']) for x in mppr}):
  rr=sorted([x for x in mppr if int(x['repeat'])==rep],key=lambda x:int(x['flow']));flows=[(int(x['src_switch']),int(x['dst_switch'])) for x in rr]
  classes,trace=select_flow_classes_greedy(g,routes,flows,[a.demand_mbps]*len(flows),a.capacity_mbps,a.stretch_cap)
  m=evaluate_assignment(g,routes,flows,classes,[a.demand_mbps]*len(flows),a.capacity_mbps)
  for item in trace:
   out.append({'repeat':rep,**{k:v for k,v in item.items() if k not in ('path','projected_peak_utilization','projected_sum_squared_utilization')},'path':'-'.join(map(str,item['path'])),'class_assignment_total_hops':m['total_hops'],'class_assignment_mean_stretch':m['mean_stretch'],'max_directed_link_utilization':m['max_directed_link_utilization'],'over_capacity_directed_links':m['over_capacity_directed_links']})
 with Path(a.out).open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
 for rep in sorted({x['repeat'] for x in out}):
  print('repeat',rep,[(x['src'],x['dst'],x['class'],x['path'],x['stretch']) for x in out if x['repeat']==rep])
 print('wrote',a.out)
if __name__=='__main__':main()

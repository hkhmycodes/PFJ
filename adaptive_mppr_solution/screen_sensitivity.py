#!/usr/bin/env python3
"""Sensitivity screen for Plane-Aware SPF's maximum plane-path stretch cap."""
from __future__ import annotations
import argparse, csv, json, statistics
from pathlib import Path
import plane_aware_spf as pa

def write_csv(path, rows):
    if not rows:return
    keys=[]
    for r in rows:
        for k in r:
            if k not in keys:keys.append(k)
    with open(path,'w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--topology-json',default='input/topology.json')
    ap.add_argument('--switches',type=int,default=30)
    ap.add_argument('--planes',type=int,default=2)
    ap.add_argument('--degree-per-plane',type=int,default=3)
    ap.add_argument('--seed',type=int,default=20261219)
    ap.add_argument('--caps',default='1.0,1.1,1.25,1.4,1.5,1.7,2.0,2.25')
    ap.add_argument('--trials',type=int,default=500)
    ap.add_argument('--flows',type=int,default=6)
    ap.add_argument('--demand-mbps',type=float,default=90.0)
    ap.add_argument('--capacity-mbps',type=float,default=100.0)
    ap.add_argument('--traffic-seed',type=int,default=920261220)
    ap.add_argument('--max-paths-per-scope',type=int,default=64)
    ap.add_argument('--out',default='pa_spf_sensitivity')
    a=ap.parse_args();out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    tp=Path(a.topology_json)
    if tp.exists():g,planes=pa.load_topology_json(tp)
    else:g,planes,_=pa.generate_factorized_graph(a.switches,a.degree_per_plane,a.planes,a.seed)
    topo=pa.validate_factorization(g,planes)
    caps=[float(x.strip()) for x in a.caps.split(',') if x.strip()]
    summary=[];all_runs=[]
    for cap in caps:
        runs,ss=pa.run_traffic_screen(g,planes,a.trials,a.flows,a.demand_mbps,
            a.capacity_mbps,cap,a.traffic_seed,a.max_paths_per_scope)
        s=dict(ss[0]);s['cap']=cap;summary.append(s)
        for r in runs:
            x=dict(r);x['stretch_cap']=cap;all_runs.append(x)
        print('cap=%.3f overload=%.2f%% maxutil=%.4f meanstretch=%.6f p95stretch=%.3f maxstretch=%.3f nonunit=%d/%d' % (
            cap,s['workloads_with_any_overloaded_directed_link_pct'],s['mean_max_directed_utilization'],
            s['mean_stretch'],s['p95_max_selected_flow_stretch'],s['maximum_selected_flow_stretch'],
            s['selected_nonunit_stretch_flows'],s['selected_flow_count']))
    write_csv(out/'stretch_cap_sensitivity.csv',summary)
    write_csv(out/'stretch_cap_sensitivity_runs.csv',all_runs)
    (out/'manifest.json').write_text(json.dumps({'topology':topo,'parameters':vars(a),
        'interpretation':'Graph-level route-load sensitivity; one frozen topology, fixed seeded traffic matrices, not packet-level throughput.'},indent=2),encoding='utf-8')
    print('Wrote',out)
if __name__=='__main__':main()

#!/usr/bin/env python3
"""Summarize Experiment 2B over independent graph trials."""
from __future__ import annotations
import argparse, csv, math, statistics
from collections import defaultdict
from pathlib import Path
from typing import Any
from scipy.stats import t as student_t

METRICS = [
    "mean_route_hops", "p95_route_hops",
    "mean_stretch_vs_union_shortest", "p95_stretch_vs_union_shortest",
    "mean_plane_transitions", "p95_plane_transitions",
    "mean_planes_used_per_route", "cross_plane_route_fraction",
    "mean_descending_candidates_per_hop", "mean_initial_potential",
    "mean_hops_over_initial_potential", "distinct_paths_per_pair",
    "distinct_path_fraction", "mean_pairwise_edge_jaccard",
    "edge_disjoint_pair_fraction", "hash_selected_plane_hops",
    "hash_selected_plane_stretch_union",
]

def summarize(values: list[float]) -> dict[str, Any]:
    n = len(values); avg = statistics.fmean(values)
    sd = statistics.stdev(values) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n else 0.0
    half = float(student_t.ppf(0.975, n-1))*se if n > 1 else None
    return {"graph_replicates": n, "mean": avg, "sd_between_graphs": sd,
            "se_between_graphs": se,
            "ci95_low": avg-half if half is not None else None,
            "ci95_high": avg+half if half is not None else None}

def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("results_dir")
    args = ap.parse_args()
    root = Path(args.results_dir)
    source = root / "replicate_metrics.csv"
    if not source.exists(): raise SystemExit(f"Missing {source}")
    with source.open(newline="", encoding="utf-8") as f: rows = list(csv.DictReader(f))
    groups: dict[tuple[str,str,str], dict[str,list[float]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        key=(row["n"],row["m"],row["algorithm"])
        for metric in METRICS:
            raw=row.get(metric,"")
            if raw not in (None, ""):
                try:
                    val=float(raw)
                    if math.isfinite(val): groups[key][metric].append(val)
                except ValueError: pass
    output=[]
    for key in sorted(groups, key=lambda z:(int(z[0]),int(z[1]),z[2])):
        item={"n":int(key[0]),"m":int(key[1]),"algorithm":key[2]}
        for metric in METRICS:
            vals=groups[key].get(metric,[])
            if vals:
                stats=summarize(vals)
                for stat,value in stats.items(): item[f"{metric}_{stat}"]=value
        output.append(item)
    dest=root/"summary_metrics.csv"
    with dest.open("w",newline="",encoding="utf-8") as f:
        fields=[]
        for row in output:
            for key in row:
                if key not in fields: fields.append(key)
        writer=csv.DictWriter(f,fieldnames=fields); writer.writeheader(); writer.writerows(output)
    print(f"Wrote {dest}")
    print("CIs use independent graph trials; within-graph pairs and flow IDs are not independent replicates.")
    return 0
if __name__=="__main__": raise SystemExit(main())

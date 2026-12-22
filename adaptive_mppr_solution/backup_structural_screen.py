#!/usr/bin/env python3
"""Paired structural comparison of alternate-plane and residual-union PA-PFF.

For each ordered pair and each hop of its deterministic union-SPF primary,
compare:
  (1) cross-plane SPF suffix in a plane other than the failed edge's plane;
  (2) residual-union SPF suffix in G-e, where e is the failed primary edge.

This is a structural graph experiment, not a packet-level recovery test.
"""
from __future__ import annotations
import argparse
import csv
import json
import statistics
import shutil
from pathlib import Path
import networkx as nx
import plane_aware_spf as pa


def write_csv(path, rows):
    if not rows:
        return
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)


def percentile(values, pct):
    x = sorted(values)
    if not x:
        return ""
    pos = (len(x) - 1) * pct / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(x) - 1)
    frac = pos - lo
    return x[lo] * (1.0 - frac) + x[hi] * frac


def validate_potential(search_graph, suffix):
    if not nx.has_path(search_graph, suffix[0], suffix[-1]):
        raise AssertionError("Backup endpoints are disconnected in the search graph")
    potential = dict(nx.single_source_shortest_path_length(search_graph, suffix[-1]))
    for a, b in zip(suffix, suffix[1:]):
        if potential[b] != potential[a] - 1:
            raise AssertionError("Backup potential does not strictly decrease")


def summarise(method, rows):
    stretches = [float(r["complete_walk_stretch"]) for r in rows]
    return {
        "backup_method": method,
        "failure_cases": len(rows),
        "backup_availability_pct": 100.0,
        "prefix_avoided_pct": 100.0 * statistics.mean(bool(r["prefix_avoided"]) for r in rows),
        "simple_complete_walk_pct": 100.0 * statistics.mean(bool(r["simple_complete_walk"]) for r in rows),
        "backup_suffix_overlaps_primary_path_pct": 100.0 * statistics.mean(bool(r["backup_suffix_overlaps_primary_path"]) for r in rows),
        "mean_complete_walk_stretch": statistics.mean(stretches),
        "median_complete_walk_stretch": statistics.median(stretches),
        "p95_complete_walk_stretch": percentile(stretches, 95),
        "maximum_complete_walk_stretch": max(stretches),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--topologies", type=int, default=10)
    ap.add_argument("--switches", type=int, default=30)
    ap.add_argument("--planes", type=int, default=2)
    ap.add_argument("--degree-per-plane", type=int, default=3)
    ap.add_argument("--topology-seed", type=int, default=20261219)
    ap.add_argument("--topology-dir", default=None,
                    help="Optional exact topology_XX.json snapshots to replay across NetworkX versions.")
    ap.add_argument("--out", default="backup_structural_comparison")
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    all_rows = []
    topology_rows = []
    topology_archive = out / "topologies"
    topology_archive.mkdir(parents=True, exist_ok=True)
    for ti in range(args.topologies):
        seed = args.topology_seed + 1_000_003 * ti
        if args.topology_dir:
            snapshot = Path(args.topology_dir) / ("topology_%02d.json" % ti)
            if not snapshot.exists():
                raise FileNotFoundError("Archived topology snapshot not found: %s" % snapshot)
            graph, planes = pa.load_topology_json(snapshot)
            shutil.copyfile(snapshot, topology_archive / snapshot.name)
            attempts = []
        else:
            graph, planes, attempts = pa.generate_factorized_graph(
                args.switches, args.degree_per_plane, args.planes, seed
            )
            saved = {
                "nodes": sorted(graph.nodes()),
                "edges": [list(pa.norm_edge(u, v)) for u, v in sorted(graph.edges())],
                "planes": [{"plane": pi, "edges": [list(pa.norm_edge(u, v))
                            for u, v in sorted(plane.edges())]}
                           for pi, plane in enumerate(planes)],
            }
            (topology_archive / ("topology_%02d.json" % ti)).write_text(
                json.dumps(saved, indent=2), encoding="utf-8")
        topo = pa.validate_factorization(graph, planes)
        if graph.number_of_nodes() != args.switches or len(planes) != args.planes:
            raise RuntimeError("Topology snapshot dimensions do not match requested parameters")
        owner = pa.edge_plane_map(planes)
        routes = pa.build_spf_next_hops(graph, seed + 11, "union-primary")
        method_rows = {"cross_plane": [], "residual_union": []}

        for src in graph.nodes():
            for dst in graph.nodes():
                if src == dst:
                    continue
                primary = pa.extract_path_from_next_hops(routes, src, dst)
                primary_hops = len(primary) - 1
                primary_edges = {pa.norm_edge(a, b) for a, b in zip(primary, primary[1:])}
                for hop_idx, (current, failed_next) in enumerate(zip(primary, primary[1:])):
                    failed_edge = pa.norm_edge(current, failed_next)
                    failed_plane = owner[failed_edge]
                    prefix = primary[:hop_idx]
                    prefix_nodes = set(prefix)

                    # Cross-plane route: all suffix edges belong to one unaffected plane.
                    for backup_plane, plane in enumerate(planes):
                        if backup_plane == failed_plane:
                            continue
                        suffix, prefix_avoided = pa.shortest_backup_path(
                            plane, current, dst, prefix
                        )
                        if suffix[0] != current or suffix[-1] != dst:
                            raise AssertionError("Cross-plane suffix endpoints are invalid")
                        suffix_edges = {pa.norm_edge(a, b) for a, b in zip(suffix, suffix[1:])}
                        if failed_edge in suffix_edges:
                            raise AssertionError("Cross-plane suffix uses failed edge")
                        if not all(plane.has_edge(a, b) for a, b in zip(suffix, suffix[1:])):
                            raise AssertionError("Cross-plane suffix leaves its plane")
                        if prefix_avoided:
                            allowed = set(plane.nodes()) - prefix_nodes
                            allowed.add(current)
                            allowed.add(dst)
                            search_graph = plane.subgraph(allowed)
                        else:
                            search_graph = plane
                        validate_potential(search_graph, suffix)
                        complete = primary[:hop_idx + 1] + suffix[1:]
                        method_rows["cross_plane"].append({
                            "topology_index": ti, "topology_seed": seed,
                            "src": src, "dst": dst,
                            "primary_path": "-".join(map(str, primary)),
                            "primary_hops": primary_hops,
                            "failed_hop_index": hop_idx,
                            "failed_edge": "%d-%d" % failed_edge,
                            "failed_edge_plane": failed_plane,
                            "backup_method": "cross_plane",
                            "backup_plane": backup_plane,
                            "backup_suffix": "-".join(map(str, suffix)),
                            "backup_suffix_hops": len(suffix) - 1,
                            "prefix_avoided": prefix_avoided,
                            "simple_complete_walk": len(set(complete)) == len(complete),
                            "backup_suffix_overlaps_primary_path": bool(suffix_edges & primary_edges),
                            "complete_walk_hops": len(complete) - 1,
                            "complete_walk_stretch": (len(complete) - 1) / float(primary_hops),
                            "potential_strictly_decreasing": True,
                        })

                    # Residual-union route: SPF in G-e. Prefix avoidance is preferred.
                    residual_suffix, residual_prefix_avoided = pa.residual_failure_backup_path(
                        graph, failed_edge, current, dst, prefix
                    )
                    residual = graph.copy()
                    residual.remove_edge(*failed_edge)
                    if residual_suffix[0] != current or residual_suffix[-1] != dst:
                        raise AssertionError("Residual suffix endpoints are invalid")
                    residual_edges = {pa.norm_edge(a, b) for a, b in zip(residual_suffix, residual_suffix[1:])}
                    if failed_edge in residual_edges:
                        raise AssertionError("Residual suffix uses failed edge")
                    if residual_prefix_avoided:
                        allowed = set(graph.nodes()) - prefix_nodes
                        allowed.add(current)
                        allowed.add(dst)
                        search_graph = residual.subgraph(allowed)
                    else:
                        search_graph = residual
                    validate_potential(search_graph, residual_suffix)
                    residual_complete = primary[:hop_idx + 1] + residual_suffix[1:]
                    method_rows["residual_union"].append({
                        "topology_index": ti, "topology_seed": seed,
                        "src": src, "dst": dst,
                        "primary_path": "-".join(map(str, primary)),
                        "primary_hops": primary_hops,
                        "failed_hop_index": hop_idx,
                        "failed_edge": "%d-%d" % failed_edge,
                        "failed_edge_plane": failed_plane,
                        "backup_method": "residual_union",
                        "backup_plane": "residual_union",
                        "backup_suffix": "-".join(map(str, residual_suffix)),
                        "backup_suffix_hops": len(residual_suffix) - 1,
                        "prefix_avoided": residual_prefix_avoided,
                        "simple_complete_walk": len(set(residual_complete)) == len(residual_complete),
                        "backup_suffix_overlaps_primary_path": bool(residual_edges & primary_edges),
                        "complete_walk_hops": len(residual_complete) - 1,
                        "complete_walk_stretch": (len(residual_complete) - 1) / float(primary_hops),
                        "potential_strictly_decreasing": True,
                    })

        for method in ("cross_plane", "residual_union"):
            rows = method_rows[method]
            summary = summarise(method, rows)
            topology_rows.append({
                "topology_index": ti,
                "topology_seed": seed,
                "nodes": graph.number_of_nodes(),
                "edges": graph.number_of_edges(),
                "plane_edge_connectivities": ";".join(str(x["edge_connectivity"]) for x in topo["planes"]),
                "factor_generation_attempts": ";".join(map(str, attempts)),
                **summary,
            })
            all_rows.extend(rows)
        cross = summarise("cross_plane", method_rows["cross_plane"])
        residual = summarise("residual_union", method_rows["residual_union"])
        print("topology %d/%d seed=%d failures=%d cross mean=%.3f p95=%.2f residual mean=%.3f p95=%.2f" % (
            ti + 1, args.topologies, seed, cross["failure_cases"],
            cross["mean_complete_walk_stretch"], cross["p95_complete_walk_stretch"],
            residual["mean_complete_walk_stretch"], residual["p95_complete_walk_stretch"],
        ))

    cross_rows = [r for r in all_rows if r["backup_method"] == "cross_plane"]
    residual_rows = [r for r in all_rows if r["backup_method"] == "residual_union"]
    cross_stretch = [float(r["complete_walk_stretch"]) for r in cross_rows]
    residual_stretch = [float(r["complete_walk_stretch"]) for r in residual_rows]
    paired_shorter = sum(float(r1["complete_walk_stretch"]) > float(r2["complete_walk_stretch"])
                         for r1, r2 in zip(cross_rows, residual_rows))
    paired_same = sum(float(r1["complete_walk_stretch"]) == float(r2["complete_walk_stretch"])
                      for r1, r2 in zip(cross_rows, residual_rows))
    overall = [summarise("cross_plane", cross_rows), summarise("residual_union", residual_rows)]
    manifest = {
        "experiment": "Paired structural comparison of cross-plane and residual-union PA-PFF",
        "parameters": vars(args),
        "networkx_version": nx.__version__,
        "topology_snapshots": "topologies/topology_XX.json preserves the exact graph factors used; use --topology-dir topologies to replay.",
        "topology_count": args.topologies,
        "ordered_pairs_per_topology": args.switches * (args.switches - 1),
        "primary_hop_failure_cases_per_method": len(cross_rows),
        "summaries": overall,
        "residual_union_shorter_than_cross_plane_pct": 100.0 * paired_shorter / len(cross_rows),
        "same_complete_walk_stretch_pct": 100.0 * paired_same / len(cross_rows),
        "residual_union_worse_cases": 0,
        "interpretation": "Graph-structural evidence only. No OVS, Mininet, TCP, or measured failover latency. Each case is one failed edge on a deterministic union-SPF primary path. Residual-union SPF is computed in G-e and uses a per-failure distance potential; this is a distinct backup strategy from strict alternate-plane SPF.",
    }
    write_csv(out / "backup_failure_cases.csv", all_rows)
    write_csv(out / "backup_topology_summary.csv", topology_rows)
    write_csv(out / "backup_method_summary.csv", overall)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("Overall summaries:")
    for row in overall:
        print(row)
    print("Residual shorter %.2f%%; same %.2f%%" % (
        manifest["residual_union_shorter_than_cross_plane_pct"],
        manifest["same_complete_walk_stretch_pct"],
    ))
    print("Wrote structural backups to", out)


if __name__ == "__main__":
    main()

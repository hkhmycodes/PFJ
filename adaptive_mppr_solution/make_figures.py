#!/usr/bin/env python3
"""Regenerate all PA-SPF/PFF figures from the archived CSV and topology outputs."""
from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
import matplotlib.pyplot as plt
import networkx as nx


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def save(fig, out, stem):
    fig.tight_layout()
    fig.savefig(out / (stem + ".png"), dpi=220)
    fig.savefig(out / (stem + ".pdf"))
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", default="results")
    ap.add_argument("--figures", default="figures")
    args = ap.parse_args()
    root = Path(args.results)
    out = Path(args.figures)
    out.mkdir(parents=True, exist_ok=True)

    # Single-topology paired graph screen (frozen paper topology).
    s125 = read_rows(root / "screen_cap_1_25" / "paired_graph_screen_summary.csv")
    s200 = read_rows(root / "screen_cap_2_0" / "paired_graph_screen_summary.csv")
    labels = ["Shortest", "Cyclic SPF ECMP-4", "Original MPPR-4", "LA-SPF-MPPR", "PA-SPF"]
    names = ["shortest", "ecmp_cyclic", "original_mppr_cyclic", "la_spf_mppr", "plane_aware_spf"]
    d125 = {r["algorithm"]: r for r in s125}
    d200 = {r["algorithm"]: r for r in s200}
    x = list(range(len(labels)))
    width = 0.36

    fig, ax = plt.subplots(figsize=(11, 5.8))
    ax.bar([v - width / 2 for v in x], [float(d125[n]["workloads_with_overload_pct"]) for n in names],
           width, label="Stretch cap 1.25")
    ax.bar([v + width / 2 for v in x], [float(d200[n]["workloads_with_overload_pct"]) for n in names],
           width, label="Stretch cap 2.0")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=12, ha="right")
    ax.set_ylabel("Workloads with at least one overloaded directed link (%)")
    ax.set_title("500-matrix graph-level overload screen on the archived PFJ topology")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)
    save(fig, out, "figure_01_overload_incidence")

    fig, ax = plt.subplots(figsize=(11, 5.8))
    ax.bar([v - width / 2 for v in x], [float(d125[n]["mean_max_directed_utilization"]) for n in names],
           width, label="Stretch cap 1.25")
    ax.bar([v + width / 2 for v in x], [float(d200[n]["mean_max_directed_utilization"]) for n in names],
           width, label="Stretch cap 2.0")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=12, ha="right")
    ax.set_ylabel("Mean maximum directed-link utilization")
    ax.set_title("Mean peak utilization across 500 workloads")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)
    save(fig, out, "figure_02_peak_utilization")

    # Stretch-cap sensitivity on the frozen topology.
    sens = read_rows(root / "stretch_sensitivity" / "stretch_cap_sensitivity.csv")
    caps = [float(r["stretch_cap"]) for r in sens]
    overload = [float(r["workloads_with_any_overloaded_directed_link_pct"]) for r in sens]
    stretch = [float(r["mean_stretch"]) for r in sens]
    fig, ax = plt.subplots(figsize=(8.5, 5.3))
    ax.plot(caps, overload, marker="o")
    ax.set_xlabel("Maximum allowed plane-path stretch cap")
    ax.set_ylabel("Workloads with overloaded directed link (%)")
    ax.set_title("PA-SPF overload sensitivity to stretch cap (500 workloads)")
    ax.grid(alpha=0.25)
    save(fig, out, "figure_03_overload_vs_stretch_cap")

    fig, ax = plt.subplots(figsize=(8.5, 5.3))
    ax.plot(caps, stretch, marker="o")
    ax.set_xlabel("Maximum allowed plane-path stretch cap")
    ax.set_ylabel("Mean selected-flow hop stretch")
    ax.set_title("PA-SPF route stretch sensitivity")
    ax.grid(alpha=0.25)
    save(fig, out, "figure_04_stretch_vs_cap")

    # Controlled failure topology and selected cross-plane paths.
    topology = json.loads((root / "topology.json").read_text(encoding="utf-8"))
    graph = nx.Graph()
    graph.add_nodes_from(topology["nodes"])
    graph.add_edges_from(tuple(e) for e in topology["edges"])
    owner = {}
    for p in topology["planes"]:
        for u, v in p["edges"]:
            owner[tuple(sorted((u, v)))] = int(p["plane"])
    pos = nx.spring_layout(graph, seed=23, iterations=250)
    fig, ax = plt.subplots(figsize=(12, 8))
    for p_idx, style in ((0, "solid"), (1, "dashed")):
        p_edges = [e for e, p in owner.items() if p == p_idx]
        nx.draw_networkx_edges(graph, pos, edgelist=p_edges, ax=ax,
                               style=style, width=1.1, alpha=0.45)
    nx.draw_networkx_nodes(graph, pos, node_size=370, ax=ax)
    nx.draw_networkx_labels(graph, pos, font_size=8, ax=ax)
    primary = [18, 10, 13]
    fwd_alt_plane = [18, 4, 2, 15, 13]
    fwd_residual = [18, 4, 0, 8, 13]
    reverse_residual_suffix = [10, 3, 0, 4, 18]
    nx.draw_networkx_edges(graph, pos, edgelist=list(zip(primary, primary[1:])),
                           ax=ax, width=4.2, style="solid", edge_color="black", label="Primary 18→13")
    nx.draw_networkx_edges(graph, pos, edgelist=list(zip(fwd_alt_plane, fwd_alt_plane[1:])),
                           ax=ax, width=2.5, style="dashed", label="Strict alternate-plane backup")
    nx.draw_networkx_edges(graph, pos, edgelist=list(zip(fwd_residual, fwd_residual[1:])),
                           ax=ax, width=3.2, style="dashdot", label="Residual-union forward backup")
    nx.draw_networkx_edges(graph, pos, edgelist=list(zip(reverse_residual_suffix, reverse_residual_suffix[1:])),
                           ax=ax, width=2.6, style="dotted", label="Residual-union reverse suffix")
    nx.draw_networkx_nodes(graph, pos, nodelist=[18], node_size=560, node_color="white",
                           edgecolors="black", linewidths=2.0, ax=ax)
    nx.draw_networkx_labels(graph, pos, labels={18: "18"}, font_size=8, ax=ax)
    ax.set_title("Controlled failure of link 18–10: alternate-plane and residual-union backups")
    ax.legend(loc="upper left")
    ax.axis("off")
    save(fig, out, "figure_05_backup_scope_case")

    backup_rows = read_rows(root / "mininet_screen_cap_2_0" / "plane_backup_diagnostics.csv")
    backup_stretches = [float(r["complete_walk_stretch"]) for r in backup_rows
                        if r.get("complete_walk_stretch", "") != ""]
    fig, ax = plt.subplots(figsize=(8.2, 5.3))
    ax.boxplot(backup_stretches, showmeans=True)
    ax.set_xticks([1])
    ax.set_xticklabels(["All backup cases"])
    ax.set_ylabel("Complete-walk stretch after failure")
    ax.set_title("Backup stretch across primary-hop failure cases (fixed six-flow matrix)")
    ax.grid(axis="y", alpha=0.25)
    save(fig, out, "figure_06_backup_stretch_distribution")

    # Multi-topology comparison and per-topology variation.
    mt125 = read_rows(root / "multi_topology_10x200_125" / "aggregate_summary.csv")
    mt200 = read_rows(root / "multi_topology_10x200_200" / "aggregate_summary.csv")
    m125 = {r["algorithm"]: float(r["workloads_with_overload_pct"]) for r in mt125}
    m200 = {r["algorithm"]: float(r["workloads_with_overload_pct"]) for r in mt200}
    fig, ax = plt.subplots(figsize=(10.5, 5.8))
    ax.bar([v - width / 2 for v in x], [m125[n] for n in names], width, label="Stretch cap 1.25")
    ax.bar([v + width / 2 for v in x], [m200[n] for n in names], width, label="Stretch cap 2.0")
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=12, ha="right")
    ax.set_ylabel("Workloads with at least one overloaded directed link (%)")
    ax.set_title("Multi-topology paired graph-level screen (10 PFJ topologies, 2,000 workloads)")
    ax.legend()
    ax.grid(axis="y", alpha=0.25)
    save(fig, out, "figure_07_multi_topology_overload")

    t125 = read_rows(root / "multi_topology_10x200_125" / "per_topology_summary.csv")
    idxs = sorted(set(int(r["topology_index"]) for r in t125))
    def per_top_values(alg):
        lookup = {int(r["topology_index"]): float(r["workloads_with_overload_pct"])
                  for r in t125 if r["algorithm"] == alg}
        return [lookup[i] for i in idxs]
    fig, ax = plt.subplots(figsize=(9.5, 5.4))
    ax.plot(idxs, per_top_values("la_spf_mppr"), marker="o", label="LA-SPF-MPPR")
    ax.plot(idxs, per_top_values("plane_aware_spf"), marker="s", label="PA-SPF")
    ax.set_xlabel("PFJ topology index")
    ax.set_ylabel("Overloaded workloads (%)")
    ax.set_title("Per-topology comparison at stretch cap 1.25 (200 workloads per topology)")
    ax.set_xticks(idxs)
    ax.legend()
    ax.grid(alpha=0.25)
    save(fig, out, "figure_08_per_topology_pa_vs_la")

    pa125 = next(r for r in mt125 if r["algorithm"] == "plane_aware_spf")
    pa200 = next(r for r in mt200 if r["algorithm"] == "plane_aware_spf")
    stretch_values = [float(pa125["mean_stretch"]), float(pa200["mean_stretch"])]
    fig, ax = plt.subplots(figsize=(7.8, 5.2))
    ax.bar([0, 1], stretch_values, tick_label=["Cap 1.25", "Cap 2.0"])
    ax.set_ylabel("Mean selected-flow hop stretch")
    ax.set_title("PA-SPF mean path stretch across 10 PFJ topologies")
    ax.set_ylim(0.995, max(1.01, max(stretch_values) + 0.002))
    ax.grid(axis="y", alpha=0.25)
    for i, value in enumerate(stretch_values):
        ax.text(i, value + 0.0002, "%.4f" % value, ha="center")
    save(fig, out, "figure_09_pa_spf_mean_stretch")


    # Paired structural comparison of the two PA-PFF backup scopes.
    structural = read_rows(root / "backup_structural_comparison" / "backup_failure_cases.csv")
    cross = [float(r["complete_walk_stretch"]) for r in structural
             if r["backup_method"] == "cross_plane"]
    residual = [float(r["complete_walk_stretch"]) for r in structural
                if r["backup_method"] == "residual_union"]
    fig, ax = plt.subplots(figsize=(8.5, 5.5))
    try:
        ax.boxplot([cross, residual], tick_labels=["Alternate-plane SPF", "Residual-union SPF (G-e)"],
                   showmeans=True, showfliers=False)
    except TypeError:  # Matplotlib < 3.9
        ax.boxplot([cross, residual], labels=["Alternate-plane SPF", "Residual-union SPF (G-e)"],
                   showmeans=True, showfliers=False)
    ax.set_ylabel("Complete-walk stretch after primary-hop failure")
    ax.set_title("Backup stretch: strict alternate-plane vs residual-union PA-PFF")
    ax.grid(axis="y", alpha=0.25)
    save(fig, out, "figure_10_paff_backup_scope_comparison")

    fig, ax = plt.subplots(figsize=(8.5, 5.5))
    for vals, label in ((cross, "Alternate-plane SPF"), (residual, "Residual-union SPF (G-e)")):
        ordered = sorted(vals)
        y = [(i + 1) / float(len(ordered)) for i in range(len(ordered))]
        ax.step(ordered, y, where="post", label=label)
    ax.set_xlabel("Complete-walk stretch after primary-hop failure")
    ax.set_ylabel("Empirical cumulative probability")
    ax.set_title("Backup stretch CDF across 17,346 failure cases")
    ax.set_xlim(left=1.0)
    ax.set_ylim(0, 1.01)
    ax.legend()
    ax.grid(alpha=0.25)
    save(fig, out, "figure_11_paff_backup_scope_cdf")

    print("All eleven PNG/PDF figure pairs written to", out.resolve())


if __name__ == "__main__":
    main()

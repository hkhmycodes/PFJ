#!/usr/bin/env python3
"""Reproduce tables and figures for the PFJ/LA-SPF Potential-FF audit run.

Compatible with Python 3.8+. Dependencies: matplotlib and networkx.
No experiment is rerun by this script; it only analyzes the archived CSV/JSON outputs.
"""
from __future__ import print_function

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import networkx as nx
from matplotlib.lines import Line2D

POLICY_ORDER = [
    "la_spf_mppr",
    "la_spf_potential_ff",
    "ovs_select",
    "ovs_select_live",
    "mppr4",
    "spf",
    "ovs_spf_ff",
]
POLICY_LABELS = {
    "la_spf_mppr": "LA-SPF-MPPR",
    "la_spf_potential_ff": "LA-SPF + Potential-FF",
    "ovs_select": "Native OVS SELECT",
    "ovs_select_live": "OVS SELECT + watch_port",
    "mppr4": "Original MPPR-4",
    "spf": "SPF",
    "ovs_spf_ff": "SPF + Fast Failover",
    "la_spf_mppr_no_ff": "LA-SPF-MPPR (no FF)",
}


def read_csv(path):
    with open(path, "r", newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fieldnames=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    if fieldnames is None:
        fieldnames = list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def fnum(value, default=None):
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def inum(value, default=None):
    x = fnum(value, default)
    return default if x is None else int(x)


def mean(values):
    return statistics.mean(values) if values else None


def stdev(values):
    return statistics.stdev(values) if len(values) > 1 else 0.0 if values else None


def fmt(x, digits=3):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "—"
    if isinstance(x, int):
        return str(x)
    return ("{:." + str(digits) + "f}").format(float(x))


def md_table(headers, rows):
    def clean(x):
        return str(x).replace("|", "\\|").replace("\n", " ")
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        out.append("| " + " | ".join(clean(v) for v in row) + " |")
    return "\n".join(out) + "\n"


def load_data(input_dir):
    manifest = json.loads((input_dir / "manifest.json").read_text(encoding="utf-8"))
    topology = json.loads((input_dir / "topology.json").read_text(encoding="utf-8"))
    throughput = read_csv(input_dir / "throughput_summary.csv")
    flow_rows = read_csv(input_dir / "throughput_flows.csv")
    failure = read_csv(input_dir / "failure_results.csv")
    diag = read_csv(input_dir / "potential_successor_diagnostics.csv")
    assignments = read_csv(input_dir / "la_spf_class_assignments.csv")
    execution = read_csv(input_dir / "policy_execution_order.csv")
    edges = read_csv(input_dir / "topology_edges.csv")
    return manifest, topology, throughput, flow_rows, failure, diag, assignments, execution, edges


def topology_audit(topology, edges):
    G = nx.Graph()
    G.add_nodes_from(topology["nodes"])
    G.add_edges_from(tuple(e) for e in topology["edges"])
    plane_graphs = {}
    edge_plane = {}
    for row in edges:
        p, u, v = int(row["plane"]), int(row["u"]), int(row["v"])
        plane_graphs.setdefault(p, nx.Graph()).add_nodes_from(topology["nodes"])
        plane_graphs[p].add_edge(u, v)
        edge_plane[tuple(sorted((u, v)))] = p
    rows = [{
        "scope": "union",
        "nodes": G.number_of_nodes(),
        "edges": G.number_of_edges(),
        "degree_min": min(dict(G.degree()).values()),
        "degree_max": max(dict(G.degree()).values()),
        "connected": nx.is_connected(G),
        "edge_connectivity": nx.edge_connectivity(G),
    }]
    for p in sorted(plane_graphs):
        g = plane_graphs[p]
        rows.append({
            "scope": "plane_{}".format(p),
            "nodes": g.number_of_nodes(),
            "edges": g.number_of_edges(),
            "degree_min": min(dict(g.degree()).values()),
            "degree_max": max(dict(g.degree()).values()),
            "connected": nx.is_connected(g),
            "edge_connectivity": nx.edge_connectivity(g),
        })
    return G, plane_graphs, edge_plane, rows


def throughput_tables(throughput):
    grouped = defaultdict(list)
    by_repeat = defaultdict(dict)
    for r in throughput:
        p = r["policy"]
        val = fnum(r.get("aggregate_receiver_goodput_mbps"))
        if val is not None:
            grouped[p].append(val)
            by_repeat[inum(r.get("repeat"))][p] = val
    rows = []
    for p in POLICY_ORDER:
        vals = grouped.get(p, [])
        if not vals:
            continue
        source_rows = [r for r in throughput if r["policy"] == p]
        rows.append({
            "policy": p,
            "label": POLICY_LABELS.get(p, p),
            "n": len(vals),
            "mean_mbps": mean(vals),
            "sd_mbps": stdev(vals),
            "median_mbps": statistics.median(vals),
            "min_mbps": min(vals),
            "max_mbps": max(vals),
            "mean_flow_mbps": mean([fnum(r.get("mean_flow_goodput_mbps")) for r in source_rows if fnum(r.get("mean_flow_goodput_mbps")) is not None]),
            "flow_entries": mean([fnum(r.get("flow_entries_installed")) for r in source_rows if fnum(r.get("flow_entries_installed")) is not None]),
            "group_entries": mean([fnum(r.get("group_entries_installed")) for r in source_rows if fnum(r.get("group_entries_installed")) is not None]),
            "group_buckets": mean([fnum(r.get("group_buckets_installed")) for r in source_rows if fnum(r.get("group_buckets_installed")) is not None]),
        })
    paired = []
    for rep in sorted(by_repeat):
        d = by_repeat[rep]
        if "la_spf_mppr" in d and "la_spf_potential_ff" in d:
            delta = d["la_spf_potential_ff"] - d["la_spf_mppr"]
            paired.append({
                "repeat": rep,
                "la_spf_mbps": d["la_spf_mppr"],
                "potential_ff_mbps": d["la_spf_potential_ff"],
                "delta_mbps": delta,
                "delta_pct_vs_la_spf": 100.0 * delta / d["la_spf_mppr"],
            })
    return rows, paired


def flow_goodput_tables(flow_rows):
    grouped = defaultdict(list)
    for r in flow_rows:
        val = fnum(r.get("receiver_goodput_mbps"))
        if val is not None:
            grouped[r["policy"]].append(val)
    rows = []
    for p in POLICY_ORDER:
        vals = grouped.get(p, [])
        if vals:
            rows.append({
                "policy": p,
                "label": POLICY_LABELS.get(p, p),
                "n_flow_observations": len(vals),
                "mean_flow_goodput_mbps": mean(vals),
                "sd_flow_goodput_mbps": stdev(vals),
                "median_flow_goodput_mbps": statistics.median(vals),
                "min_flow_goodput_mbps": min(vals),
                "max_flow_goodput_mbps": max(vals),
            })
    return rows


def failure_tables(failure):
    compact = []
    for r in failure:
        compact.append({
            "repeat": inum(r.get("repeat")),
            "policy": r.get("policy"),
            "link_down_seen_by_ovs": r.get("link_down_seen_by_ovs"),
            "backup_port_tx_bytes": inum(r.get("backup_port_tx_bytes"), 0),
            "ping_sent": inum(r.get("ping_sent")),
            "ping_received": inum(r.get("ping_received")),
            "ping_loss_pct_total_trial": fnum(r.get("ping_loss_pct_total_trial")),
            "failure_recovery_latency_s": fnum(r.get("failure_recovery_latency_s")),
            "receiver_goodput_mbps": fnum(r.get("receiver_goodput_mbps")),
            "iperf_exit_code": inum(r.get("iperf_exit_code")),
            "iperf_parse_error": (r.get("iperf_parse_error") or "").split("\\n")[0][:120],
            "flow_entries": inum(r.get("installed_flow_entries")),
            "groups": inum(r.get("installed_group_entries")),
            "buckets": inum(r.get("installed_group_buckets")),
        })
    return compact


def path_edges(path_string):
    nodes = [int(x) for x in path_string.split("-") if x != ""]
    return list(zip(nodes, nodes[1:]))


def route_plane_rows(manifest, edge_plane):
    case = manifest.get("potential_ff_failure_case") or {}
    rows = []
    routes = [
        ("primary", case.get("primary_path", [])),
        ("predicted_union_potential_backup", case.get("predicted_backup_path", [])),
    ]
    for name, path in routes:
        for idx, (u, v) in enumerate(zip(path, path[1:]), 1):
            p = edge_plane.get(tuple(sorted((int(u), int(v)))))
            rows.append({"route": name, "hop": idx, "from": int(u), "to": int(v), "plane": p})
    return rows


def write_outputs(out_dir, manifest, topology, throughput_rows, paired_rows, flow_stats_rows, failure_rows, diag, route_rows, topology_rows, assignments):
    out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(out_dir / "table_throughput_by_policy.csv", throughput_rows)
    write_csv(out_dir / "table_paired_la_spf_delta.csv", paired_rows)
    write_csv(out_dir / "table_flow_goodput_by_policy.csv", flow_stats_rows)
    write_csv(out_dir / "table_failure_trial_diagnostics.csv", failure_rows)
    write_csv(out_dir / "table_potential_successor_diagnostics.csv", diag)
    write_csv(out_dir / "table_failure_route_plane_mapping.csv", route_rows)
    write_csv(out_dir / "table_topology_checks.csv", topology_rows)
    assignment_table = []
    for r in assignments:
        assignment_table.append({
            "flow_index": int(r["flow_index"]), "src": int(r["src"]), "dst": int(r["dst"]),
            "class": int(r["class"]), "path": r["path"], "hops": int(r["hops"]),
            "stretch": float(r["stretch"]),
            "projected_peak_utilization": float(r["projected_peak_utilization"]),
            "projected_sum_squared_utilization": float(r["projected_sum_squared_utilization"]),
        })
    write_csv(out_dir / "table_traffic_matrix_and_classes.csv", assignment_table)
    write_text(out_dir / "table_traffic_matrix_and_classes.md", md_table(
        ["Flow", "Source", "Destination", "Class", "Primary route", "Hops", "Stretch"],
        [[r["flow_index"], r["src"], r["dst"], r["class"], r["path"], r["hops"], fmt(r["stretch"],3)] for r in assignment_table]
    ))

    rows = []
    for r in throughput_rows:
        rows.append([r["label"], r["n"], fmt(r["mean_mbps"], 2), fmt(r["sd_mbps"], 2), fmt(r["min_mbps"], 2), fmt(r["max_mbps"], 2)])
    write_text(out_dir / "table_throughput_by_policy.md", md_table(["Policy", "n", "Mean Mbps", "SD", "Min", "Max"], rows))

    rows = []
    for r in paired_rows:
        rows.append([r["repeat"] + 1, fmt(r["la_spf_mbps"],2), fmt(r["potential_ff_mbps"],2), fmt(r["delta_mbps"],2), fmt(r["delta_pct_vs_la_spf"],2)+"%"])
    write_text(out_dir / "table_paired_la_spf_delta.md", md_table(["Repeat", "LA-SPF Mbps", "Potential-FF Mbps", "Delta Mbps", "Delta %"], rows))

    rows = []
    for r in flow_stats_rows:
        rows.append([r["label"], r["n_flow_observations"], fmt(r["mean_flow_goodput_mbps"],2), fmt(r["sd_flow_goodput_mbps"],2), fmt(r["median_flow_goodput_mbps"],2), fmt(r["min_flow_goodput_mbps"],2), fmt(r["max_flow_goodput_mbps"],2)])
    write_text(out_dir / "table_flow_goodput_by_policy.md", md_table(["Policy", "n flow obs.", "Mean Mbps", "SD", "Median", "Min", "Max"], rows))

    rows = []
    for r in diag:
        rows.append([r["class"], r["forwarding_states"], r["groups_with_multiple_buckets"], fmt(100*r["fraction_groups_with_backup"], 1)+"%", fmt(100*r["single_link_local_backup_coverage"], 1)+"%", fmt(r["backup_stretch_mean"], 3), fmt(r["backup_stretch_p95"], 3), fmt(r["backup_stretch_max"], 3)])
    write_text(out_dir / "table_potential_successor_diagnostics.md", md_table(["Class", "States", "Multi-bucket states", "States with backup", "Route-edge coverage", "Backup stretch mean", "P95", "Max"], rows))

    cost_rows = []
    for r in throughput_rows:
        cost_rows.append({"policy": r["policy"], "label": r["label"], "flow_entries": int(round(r["flow_entries"])), "group_entries": int(round(r["group_entries"])), "group_buckets": int(round(r["group_buckets"]))})
    write_csv(out_dir / "table_openflow_state_cost.csv", cost_rows)
    rows = []
    for r in cost_rows:
        rows.append([r["label"], r["flow_entries"], r["group_entries"], r["group_buckets"]])
    write_text(out_dir / "table_openflow_state_cost.md", md_table(["Policy", "Flow entries", "Group entries", "Group buckets"], rows))

    rows = []
    for r in route_rows:
        rows.append([r["route"], r["hop"], "{}→{}".format(r["from"], r["to"]), "Plane {}".format(r["plane"]) if r["plane"] is not None else "unknown"])
    write_text(out_dir / "table_failure_route_plane_mapping.md", md_table(["Route", "Hop", "Edge", "Plane"], rows))

    rows = []
    for r in topology_rows:
        rows.append([r["scope"], r["nodes"], r["edges"], r["degree_min"], r["degree_max"], r["connected"], r["edge_connectivity"]])
    write_text(out_dir / "table_topology_checks.md", md_table(["Scope", "Nodes", "Edges", "Min degree", "Max degree", "Connected", "Edge connectivity"], rows))

    # Compact failure-trial table; all rows are retained in CSV, parse error shortened here.
    rows = []
    for r in failure_rows:
        rows.append([r["repeat"], POLICY_LABELS.get(r["policy"], r["policy"]), r["link_down_seen_by_ovs"], r["backup_port_tx_bytes"], r["ping_sent"], r["ping_received"], fmt(r["ping_loss_pct_total_trial"], 1), fmt(r["failure_recovery_latency_s"], 4), fmt(r["receiver_goodput_mbps"], 2), r["iperf_exit_code"]])
    write_text(out_dir / "table_failure_trial_diagnostics.md", md_table(["Rep", "Policy", "OVS Link Down", "Backup TX bytes", "Ping sent", "Ping received", "Whole-trial loss", "Recovery s", "Goodput Mbps", "iperf rc"], rows))

    # Data-quality decision table.
    noff = [r for r in failure_rows if r["policy"] == "la_spf_mppr_no_ff"]
    ff = [r for r in failure_rows if r["policy"] == "la_spf_potential_ff"]
    valid_recovery = [r for r in failure_rows if r["failure_recovery_latency_s"] is not None]
    quality = [
        ["OVS Link Down observed", "10/10", "Usable as confirmation that the interface state changed."],
        ["Backup-port TX bytes", "5/5 Potential-FF trials > 0; 0/5 no-FF", "Evidence of egress activity on nominated backup port; not proof of end-to-end delivery."],
        ["iperf3 completion", "0/10 successful valid receiver measurements", "No usable failure-period TCP goodput or retransmission comparison."],
        ["Ping sample counts", "no-FF 362–363; Potential-FF 69–72", "Observation windows differ; whole-trial loss percentages are not comparable."],
        ["Recovery latency", "{} record(s) present, not paired".format(len(valid_recovery)), "No valid paired recovery-latency estimate."],
        ["Failure-test interpretation", "Exploratory / instrumentation-limited", "Do not present ping loss or iperf failure data as evidence of recovery superiority."],
    ]
    write_text(out_dir / "table_failure_data_quality.md", md_table(["Check", "Observed", "Interpretation"], quality))
    write_csv(out_dir / "table_failure_data_quality.csv", [
        {"check": a, "observed": b, "interpretation": c} for a, b, c in quality
    ])

    params = manifest.get("parameters", {})
    run_config = [
        {"parameter": k, "value": json.dumps(v) if isinstance(v, (list, dict)) else str(v)}
        for k, v in params.items()
    ]
    write_csv(out_dir / "table_run_configuration.csv", run_config)
    write_text(out_dir / "table_run_configuration.md", md_table(["Parameter", "Recorded value"], [[r["parameter"], r["value"]] for r in run_config]))

    summary = {
        "source_run_created_utc": manifest.get("created_utc"),
        "parameters": manifest.get("parameters", {}),
        "topology": manifest.get("topology", {}),
        "throughput_by_policy": throughput_rows,
        "paired_la_spf_vs_potential_ff": paired_rows,
        "per_flow_goodput_by_policy": flow_stats_rows,
        "failure_trial_row_count": len(failure_rows),
        "failure_rows_with_recovery_latency": len(valid_recovery),
        "failure_rows_with_receiver_goodput": sum(1 for r in failure_rows if r["receiver_goodput_mbps"] is not None),
        "failure_rows_link_down_seen": sum(1 for r in failure_rows if str(r["link_down_seen_by_ovs"]).lower() == "true"),
        "potential_ff_backup_port_positive_rows": sum(1 for r in failure_rows if r["policy"] == "la_spf_potential_ff" and (r["backup_port_tx_bytes"] or 0) > 0),
        "topology_checks": topology_rows,
        "failure_route_plane_mapping": route_rows,
    }
    write_text(out_dir / "derived_summary.json", json.dumps(summary, indent=2))


def make_figures(fig_dir, throughput_rows, paired_rows, flow_rows, diag, failure_rows, G, edge_plane, route_plane_rows_data):
    fig_dir.mkdir(parents=True, exist_ok=True)

    # Figure 1: throughput mean +/- sample SD.
    labels, vals, errs = [], [], []
    for r in throughput_rows:
        labels.append(r["label"])
        vals.append(r["mean_mbps"])
        errs.append(r["sd_mbps"])
    fig, ax = plt.subplots(figsize=(11, 5.8))
    x = list(range(len(vals)))
    ax.bar(x, vals, yerr=errs, capsize=4)
    ax.set_xticks(x)
    ax.set_xticklabels(labels, rotation=24, ha="right")
    ax.set_ylabel("Aggregate receiver goodput (Mbit/s)")
    ax.set_title("Normal-operation throughput: mean and sample SD (5 repeats)")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_01_throughput_mean_sd.png", dpi=220)
    fig.savefig(fig_dir / "figure_01_throughput_mean_sd.pdf")
    plt.close(fig)

    # Figure 2: paired per-repeat comparison for the two LA-SPF variants.
    fig, ax = plt.subplots(figsize=(7.2, 4.8))
    reps = [r["repeat"] + 1 for r in paired_rows]
    a = [r["la_spf_mbps"] for r in paired_rows]
    b = [r["potential_ff_mbps"] for r in paired_rows]
    ax.plot(reps, a, marker="o", linewidth=1.8, label="LA-SPF-MPPR")
    ax.plot(reps, b, marker="s", linewidth=1.8, label="LA-SPF + Potential-FF")
    for i in range(len(reps)):
        ax.plot([reps[i], reps[i]], [a[i], b[i]], linestyle=":", alpha=0.6)
    ax.set_xlabel("Matched repetition")
    ax.set_ylabel("Aggregate receiver goodput (Mbit/s)")
    ax.set_title("Matched throughput observations: LA-SPF variants")
    ax.set_xticks(reps)
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_02_paired_la_spf_vs_pff.png", dpi=220)
    fig.savefig(fig_dir / "figure_02_paired_la_spf_vs_pff.pdf")
    plt.close(fig)

    # Figure 3: structural successor availability and route-edge coverage.
    fig, ax = plt.subplots(figsize=(8.2, 4.8))
    classes = [int(r["class"]) for r in diag]
    a = [100.0 * float(r["fraction_groups_with_backup"]) for r in diag]
    b = [100.0 * float(r["single_link_local_backup_coverage"]) for r in diag]
    width = 0.36
    xx = list(range(len(classes)))
    ax.bar([v-width/2 for v in xx], a, width=width, label="Forwarding states with >1 tight next hop")
    ax.bar([v+width/2 for v in xx], b, width=width, label="Primary route-edge cases with local backup")
    ax.set_xticks(xx)
    ax.set_xticklabels(["Class {}".format(c) for c in classes])
    ax.set_ylabel("Percentage (%)")
    ax.set_title("Structural potential-backup availability by LA-SPF class")
    ax.grid(axis="y", alpha=0.25)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_03_backup_coverage_by_class.png", dpi=220)
    fig.savefig(fig_dir / "figure_03_backup_coverage_by_class.pdf")
    plt.close(fig)

    # Figure 4: flow entries.
    fig, ax = plt.subplots(figsize=(10.3, 4.8))
    xs = list(range(len(throughput_rows)))
    ax.bar(xs, [r["flow_entries"] for r in throughput_rows])
    ax.set_xticks(xs)
    ax.set_xticklabels([r["label"] for r in throughput_rows], rotation=24, ha="right")
    ax.set_ylabel("Installed Flow Entries")
    ax.set_title("OpenFlow flow-table entries per policy")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_04_flow_entries.png", dpi=220)
    fig.savefig(fig_dir / "figure_04_flow_entries.pdf")
    plt.close(fig)

    # Figure 5: group entries and buckets.
    fig, ax = plt.subplots(figsize=(10.3, 4.8))
    width = 0.36
    ax.bar([v-width/2 for v in xs], [r["group_entries"] for r in throughput_rows], width=width, label="Group entries")
    ax.bar([v+width/2 for v in xs], [r["group_buckets"] for r in throughput_rows], width=width, label="Group buckets")
    ax.set_xticks(xs)
    ax.set_xticklabels([r["label"] for r in throughput_rows], rotation=24, ha="right")
    ax.set_ylabel("Count")
    ax.set_title("OpenFlow group-state footprint per policy")
    ax.grid(axis="y", alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_05_group_state_cost.png", dpi=220)
    fig.savefig(fig_dir / "figure_05_group_state_cost.pdf")
    plt.close(fig)

    # Figure 6: exact topology with failed primary and predicted local FF path.
    pos = nx.spring_layout(G, seed=20261219, k=0.65, iterations=150)
    fig, ax = plt.subplots(figsize=(10.5, 8.5))
    p0 = [e for e, p in edge_plane.items() if p == 0]
    p1 = [e for e, p in edge_plane.items() if p == 1]
    nx.draw_networkx_edges(G, pos, edgelist=p0, ax=ax, width=1.2, style="solid", alpha=0.55)
    nx.draw_networkx_edges(G, pos, edgelist=p1, ax=ax, width=1.2, style="dashed", alpha=0.55)
    nx.draw_networkx_nodes(G, pos, ax=ax, node_size=260, node_color="#f4f4f4", edgecolors="#333333", linewidths=0.8)
    nx.draw_networkx_labels(G, pos, ax=ax, font_size=7)
    primary = [tuple(sorted((r["from"], r["to"]))) for r in route_plane_rows_data if r["route"] == "primary"]
    backup = [tuple(sorted((r["from"], r["to"]))) for r in route_plane_rows_data if r["route"] == "predicted_union_potential_backup"]
    nx.draw_networkx_edges(G, pos, edgelist=primary, ax=ax, width=4.0, edge_color="#d62728")
    nx.draw_networkx_edges(G, pos, edgelist=backup, ax=ax, width=4.0, edge_color="#2ca02c")
    handles = [
        Line2D([0], [0], color="#555555", linestyle="-", lw=1.8, label="Plane 0 substrate"),
        Line2D([0], [0], color="#555555", linestyle="--", lw=1.8, label="Plane 1 substrate"),
        Line2D([0], [0], color="#d62728", lw=4, label="Primary path 27→12"),
        Line2D([0], [0], color="#2ca02c", lw=4, label="Predicted local Potential-FF path"),
    ]
    ax.legend(handles=handles, loc="best", fontsize=8)
    ax.set_title("Archived PFJ topology and controlled failure paths\n(edge styles denote plane membership; highlighted routes are the recorded paths)")
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_06_failure_topology_and_paths.png", dpi=240)
    fig.savefig(fig_dir / "figure_06_failure_topology_and_paths.pdf")
    plt.close(fig)

    # Figure 7: failure-trial evidence/measurement completeness, not performance comparison.
    noff = [r for r in failure_rows if r["policy"] == "la_spf_mppr_no_ff"]
    ff = [r for r in failure_rows if r["policy"] == "la_spf_potential_ff"]
    fig, axes = plt.subplots(1, 2, figsize=(10.2, 4.6))
    labels = ["no FF"] * len(noff) + ["Potential-FF"] * len(ff)
    bytes_values = [r["backup_port_tx_bytes"] for r in noff + ff]
    colors = ["#7f7f7f"] * len(noff) + ["#2ca02c"] * len(ff)
    axes[0].bar(list(range(1, len(bytes_values)+1)), bytes_values, color=colors)
    axes[0].set_xticks(list(range(1, len(bytes_values)+1)))
    axes[0].set_xlabel("Trial (first 5: no FF; last 5: Potential-FF)")
    axes[0].set_ylabel("TX bytes on nominated backup port")
    axes[0].set_title("Backup-port egress activity")
    axes[0].grid(axis="y", alpha=0.25)
    sent = [r["ping_sent"] for r in noff + ff]
    axes[1].bar(list(range(1, len(sent)+1)), sent, color=colors)
    axes[1].set_xticks(list(range(1, len(sent)+1)))
    axes[1].set_xlabel("Trial (first 5: no FF; last 5: Potential-FF)")
    axes[1].set_ylabel("Ping probes sent")
    axes[1].set_title("Unequal probe observation counts")
    axes[1].grid(axis="y", alpha=0.25)
    fig.suptitle("Failure-test instrumentation diagnostics (not a recovery-performance comparison)")
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_07_failure_measurement_diagnostics.png", dpi=220)
    fig.savefig(fig_dir / "figure_07_failure_measurement_diagnostics.pdf")
    plt.close(fig)


    # Figure 8: per-flow goodput distribution over 5 repeats (30 observations/policy).
    fig, ax = plt.subplots(figsize=(11, 5.5))
    box_data, box_labels = [], []
    for p in POLICY_ORDER:
        vals = [fnum(r.get("receiver_goodput_mbps")) for r in flow_rows if r.get("policy") == p]
        vals = [v for v in vals if v is not None]
        if vals:
            box_data.append(vals)
            box_labels.append(POLICY_LABELS.get(p, p))
    ax.boxplot(box_data, labels=box_labels, showmeans=True, showfliers=True)
    ax.set_xticklabels(box_labels, rotation=24, ha="right")
    ax.set_ylabel("Per-flow receiver goodput (Mbit/s)")
    ax.set_title("Per-flow goodput distribution across five repeats")
    ax.grid(axis="y", alpha=0.25)
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_08_per_flow_goodput_distribution.png", dpi=220)
    fig.savefig(fig_dir / "figure_08_per_flow_goodput_distribution.pdf")
    plt.close(fig)



    # Figure 9: architecture flow of the evaluated union-potential FF design.
    from matplotlib.patches import FancyBboxPatch, FancyArrowPatch
    fig, ax = plt.subplots(figsize=(12, 5.8))
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 6)
    ax.axis("off")
    boxes = [
        (0.35, 3.55, 2.05, 1.35, "PFJ topology\nunion of K spanning planes"),
        (2.85, 3.55, 2.15, 1.35, "Existing LA-SPF-MPPR\nroute classes + ingress choice"),
        (5.45, 3.55, 2.15, 1.35, "Weighted potential\nH[t,c](v) per state"),
        (8.05, 3.55, 2.15, 1.35, "Tight successor set\nH(v)=w(v,u)+H(u)"),
        (8.05, 0.95, 2.15, 1.35, "OpenFlow FF group\nprimary + backup buckets"),
        (4.95, 0.95, 2.15, 1.35, "Local port-down event\nselect next live bucket"),
        (1.85, 0.95, 2.15, 1.35, "Continue on same\n(destination, class) VLAN"),
    ]
    for x, y, w, h, label in boxes:
        patch = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.08,rounding_size=0.12", linewidth=1.3, edgecolor="#333333", facecolor="#f3f5f7")
        ax.add_patch(patch)
        ax.text(x+w/2, y+h/2, label, ha="center", va="center", fontsize=9.5)
    arrows = [
        ((2.4,4.22),(2.85,4.22)),
        ((5.0,4.22),(5.45,4.22)),
        ((7.6,4.22),(8.05,4.22)),
        ((9.12,3.55),(9.12,2.30)),
        ((8.05,1.62),(7.10,1.62)),
        ((4.95,1.62),(4.00,1.62)),
    ]
    for start, end in arrows:
        ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=14, linewidth=1.3, color="#555555"))
    ax.text(6.0, 5.45, "Evaluated Potential-FF forwarding design", ha="center", va="center", fontsize=14, weight="bold")
    ax.text(6.0, 0.35, "The same positive potential decreases at every selected hop; the class/VLAN is unchanged.\nPlane membership biases edge weights but does not constrain the complete path to one plane.", ha="center", va="center", fontsize=9, color="#333333")
    fig.tight_layout()
    fig.savefig(fig_dir / "figure_09_potential_ff_architecture.png", dpi=220)
    fig.savefig(fig_dir / "figure_09_potential_ff_architecture.pdf")
    plt.close(fig)


def build_report(report_path, manifest, topology_rows, throughput_rows, paired_rows, flow_stats_rows, diag, failure_rows, route_rows, assignments):
    params = manifest.get("parameters", {})
    topo = manifest.get("topology", {})
    t = {r["policy"]: r for r in throughput_rows}
    pff = t.get("la_spf_potential_ff", {})
    base = t.get("la_spf_mppr", {})
    delta = None
    if base.get("mean_mbps") is not None and pff.get("mean_mbps") is not None:
        delta = pff["mean_mbps"] - base["mean_mbps"]
    delta_pct = (100.0 * delta / base["mean_mbps"]) if delta is not None else None
    noff = [r for r in failure_rows if r["policy"] == "la_spf_mppr_no_ff"]
    ff = [r for r in failure_rows if r["policy"] == "la_spf_potential_ff"]
    ff_bytes = [r["backup_port_tx_bytes"] for r in ff]
    recs = [r for r in failure_rows if r["failure_recovery_latency_s"] is not None]
    goodput_count = sum(1 for r in failure_rows if r["receiver_goodput_mbps"] is not None)
    pff_diag = [r for r in diag if int(r["class"]) == 1][0]

    topo_md = md_table(["Scope", "Nodes", "Edges", "Degree range", "Connected", "Edge connectivity"], [
        [r["scope"], r["nodes"], r["edges"], "{}–{}".format(r["degree_min"], r["degree_max"]), r["connected"], r["edge_connectivity"]] for r in topology_rows
    ])
    tp_md = md_table(["Policy", "n", "Mean Mbps", "SD", "Min", "Max"], [
        [r["label"], r["n"], fmt(r["mean_mbps"],2), fmt(r["sd_mbps"],2), fmt(r["min_mbps"],2), fmt(r["max_mbps"],2)] for r in throughput_rows
    ])
    flow_md = md_table(["Policy", "n flow obs.", "Mean Mbps", "SD", "Median", "Min", "Max"], [
        [r["label"], r["n_flow_observations"], fmt(r["mean_flow_goodput_mbps"],2), fmt(r["sd_flow_goodput_mbps"],2), fmt(r["median_flow_goodput_mbps"],2), fmt(r["min_flow_goodput_mbps"],2), fmt(r["max_flow_goodput_mbps"],2)] for r in flow_stats_rows
    ])
    diag_md = md_table(["Class", "States with backup", "Route-edge coverage", "Mean stretch", "P95 stretch", "Max stretch"], [
        [r["class"], fmt(100*float(r["fraction_groups_with_backup"]),1)+"%", fmt(100*float(r["single_link_local_backup_coverage"]),1)+"%", fmt(r["backup_stretch_mean"],3), fmt(r["backup_stretch_p95"],3), fmt(r["backup_stretch_max"],3)] for r in diag
    ])
    assignment_md = md_table(["Flow", "Source", "Destination", "Class", "Primary route", "Hops", "Stretch"], [
        [r["flow_index"], r["src"], r["dst"], r["class"], r["path"], r["hops"], fmt(r["stretch"],3)] for r in assignments
    ])
    route_md = md_table(["Route", "Hop", "Edge", "Plane"], [
        [r["route"], r["hop"], "{}–{}".format(r["from"],r["to"]), r["plane"]] for r in route_rows
    ])
    report = """# PFJ / LA-SPF-MPPR Potential-Guided Fast Failover: Research Audit

**Audit status:** completed analysis of the archived `pff_main` run. This is an audit of existing outputs, not a new Mininet execution.

## 1. Scope and research alignment

This experiment is an additive evaluation of the current PFJ + centralized/offline LA-SPF-MPPR design. It preserves the existing PFJ factor generator, weighted route construction, four route classes, greedy ingress class selection, and flow-pinned class/VLAN forwarding. The proposed Potential-FF modification installs multiple tight next hops for a fixed destination/class potential and uses OpenFlow Fast-Failover groups for local port-down handling.

It does **not** implement Per-Plane Link-State, DSN, a distributed control plane, or plane-locked end-to-end routing. Plane membership influences route weights, but paths are computed over the union graph. This distinction is important for interpreting the failure case below.

## 2. Run configuration and environment

- Run timestamp (UTC): `{created}`
- Runtime: `{python}`
- Platform: `{platform}`
- NetworkX: `{networkx}`
- PFJ: {nodes} switches, {edges} inter-switch links, {degree} total degree, {planes} spanning factors of degree {q}.
- Traffic matrix: six fixed source/destination pairs, repeated across policies; same LA-SPF class assignment in each repetition.
- Normal throughput: {duration}s per trial, {repeats} repetitions, link capacity {bw} Mbit/s, delay {delay}, queue limit {queue}.
- LA-SPF parameters: `epsilon={epsilon}`, primary stretch cap `{stretch}`; four classes; eight randomized BFS reference trees per plane for MPPR family construction.
- Failure test: {failure_repeats} paired repetitions per variant, link-down duration {failure_duration}s, warm-up {warmup}s, Ping interval {ping_interval}s.

The six traffic pairs and their selected LA-SPF classes were:

{assignment_table}

Mininet and OVS version strings were not captured in the run manifest. The failure log includes an iperf3 3.7 error response, but the successful throughput phase does not provide an explicit version field.

## 3. Topology checks

The archived graph is a 30-node, 90-edge, 6-regular union of two edge-disjoint spanning 3-regular factors. Re-analysis of the exact `topology_edges.csv` confirms both planes are connected and each has edge-connectivity 3; the union has edge-connectivity 6. These are properties of this generated instance, not evidence of a statistical guarantee over every generated PFJ sample.

{topology_table}

## 4. Normal-operation throughput

The table reports aggregate receiver goodput across the six concurrent flows. Each policy has five repetitions on one fixed topology and one fixed traffic matrix. Values are descriptive mean and sample standard deviation; no generalization to other topologies or workloads is justified.

{throughput_table}

The LA-SPF-MPPR mean was **{base_mean} Mbit/s** (SD {base_sd}); LA-SPF + Potential-FF was **{pff_mean} Mbit/s** (SD {pff_sd}). The paired per-repetition mean difference (Potential-FF minus LA-SPF) was **{delta} Mbit/s ({delta_pct}%)**. This small descriptive decrease indicates that the FF installation did not materially reduce aggregate goodput in this particular normal-operation test. It is not a statistical non-inferiority result.

The OVS SELECT variants exhibited much larger run-to-run variability in this workload. That observation should be reported as a result of this particular fixed traffic matrix and OVS/Mininet setup, not as evidence that LA-SPF generally outperforms ECMP.

Per-flow receiver-goodput observations (30 flow observations per policy: six flows across five repetitions) are summarized below. These repeated observations are clustered by the same six source/destination pairs and should not be treated as 30 independent topologies or independent traffic matrices.

{flow_goodput_table}

## 5. Potential-successor coverage and route stretch

{diagnostics_table}

The structural diagnostics are computed over 870 forwarding states per class (30 destinations × 29 non-destination switches). For Class 1, only {c1_backup_pct}% of forwarding states had more than one tight successor, and {c1_route_coverage}% of tested primary-route-edge cases had a local potential-preserving backup. These percentages have different denominators and must not be conflated. Backup stretch is reported only for cases where such a local backup exists.

The current Potential-FF algorithm preserves the same weighted potential `H[t,c]` at every hop. With strictly positive link weights, every selected next hop decreases that potential, so local switching among installed tight successors is loop-free for a fixed destination/class forwarding state. This is a property of the forwarding construction; it does not imply that a backup exists for every failed route edge.

## 6. OpenFlow state cost

The LA-SPF and LA-SPF + Potential-FF policies each installed 3,642 flow entries. Potential-FF additionally installed 1,111 group entries and 2,903 group buckets on this topology. By comparison, the OVS SELECT/SELECT-live and SPF-FF baselines installed 419 group entries and 1,301 buckets. Thus the current Potential-FF implementation has a substantial group-state footprint. This count is an implementation-level table/group count and does not by itself establish hardware resource feasibility.

## 7. Controlled failure trial: what the data supports

The paired failure experiment used flow `27→12`, Class 1, with link `27–3` disabled at switch 27. OVS reported the selected port down in all 10 trials. The no-FF trials recorded zero bytes on the nominated backup egress port. The Potential-FF trials recorded {ff_byte_min}–{ff_byte_max} transmitted bytes on that port (positive in all five trials). This is evidence that the FF group caused egress activity on the nominated backup port.

It is **not** evidence of successful end-to-end recovery:

- no failure-trial row contains valid receiver Goodput, receiver bytes, or sender retransmission measurements;
- no paired recovery-latency estimate is available ({recovery_rows} latency field(s) populated across ten rows, not paired). The single populated 4.312 ms field belongs to a no-FF trial; the script timestamps the event immediately before issuing `ifconfig down`, so this first post-timestamp reply may have been in flight before the link-down took effect and is not a defensible recovery measurement;
- the no-FF iperf3 clients were killed with exit code `-9`, while Potential-FF trials returned `server is busy running a test` (exit code 1);
- Ping observation counts differ sharply: no-FF 362–363 probes, Potential-FF 69–72. The script waits for iperf3 to finish before stopping and parsing Ping, so the iperf outcomes produce unequal Ping observation windows. Therefore whole-trial Ping-loss percentages are not comparable between variants.

The existing failure-trial results must consequently be treated as **instrumentation-limited exploratory evidence**. Do not use the Ping-loss percentages or iperf fields as evidence of superior recovery.

## 8. Plane-membership audit of the selected failure case

A critical clarification: the primary route is not plane-confined. Its first two edges are in Plane 1 and its last edge is in Plane 0. The predicted local Potential-FF route uses Plane 1 for all three hops. Thus the current algorithm uses plane-aware weights but computes on the union graph; it does not enforce a single plane per path, nor does it select a complete backup route from the other plane.

{route_table}

This is consistent with the script's formulation: the FF buckets are tight successors under the same union-graph weighted potential `H[t,c]`, and the class VLAN is unchanged end-to-end. The current run therefore evaluates **union-potential local failover**, not plane-aware cross-plane failover.

## 9. Audit conclusions

1. **Normal operation:** Potential-FF retained near-identical aggregate goodput to LA-SPF-MPPR in this one five-repeat workload (−0.31% descriptive mean difference).
2. **Structural availability:** local tight successors exist for only a subset of route-edge cases; coverage varies materially by class and is lowest for Class 1 in this topology.
3. **Forwarding-state cost:** the current Potential-FF policy adds 1,111 groups and 2,903 buckets relative to LA-SPF-MPPR.
4. **Failure handling:** OVS link-down detection was observed in all trials, and positive backup-port egress bytes occurred in all five Potential-FF trials. End-to-end recovery, TCP goodput, retransmission behavior, and recovery latency were not validly measured.
5. **PFJ plane utilization:** the selected fallback remained in Plane 1, while the primary route mixed both planes. This experiment does not yet demonstrate cross-plane failover or plane-disjoint protection.

## 10. Required fixes before the next failure experiment

- Run a **Ping-only** paired failure experiment first; do not couple the Ping observation window to iperf process completion.
- Restart or isolate iperf3 server sessions between each paired trial (and preferably allocate a fresh port/session per trial); verify server availability before starting the client.
- Record timestamps for link-down, first failed probe, first restored probe, and sustained restoration (e.g. several consecutive replies), rather than deriving recovery from only the first post-event reply.
- Measure both forward and reverse directions. A one-way FF path is insufficient for TCP/round-trip connectivity.
- Preserve a per-trial packet counter/port counter snapshot before and after failure, and record the actual FF bucket selected.
- For the PFJ-specific extension, compare union-potential local FF with a separate plane-aware backup policy; ensure the backup route remains in a different plane and verify complete path edge-disjointness. Do not change the current LA-SPF base selector while making this comparison.
- Re-run across multiple topology seeds and multiple failure cases before making general resilience claims.

## 11. Files and reproduction

Raw outputs are preserved under `data/raw/pff_main/`; the original submitted RAR is preserved under `data/source/`. `scripts/analyze_pff_main.py` regenerates the tables and figures without rerunning Mininet. The runner snapshot is included under `data/source/potential_ff_mininet.py`; the run manifest does not record the runtime SHA-256 of that script, so exact runtime-code identity is not independently established by the archived manifest.
""".format(
        created=manifest.get("created_utc", "unknown"), python=manifest.get("python", "not recorded").split("\\n")[0],
        platform=manifest.get("platform", "not recorded"), networkx=manifest.get("networkx", "not recorded"),
        nodes=topo.get("nodes", "?"), edges=topo.get("edges", "?"), degree=topo.get("degree", "?"),
        planes=topo.get("planes", "?"), q=topo.get("degree_per_plane", "?"),
        duration=params.get("duration", "?"), repeats=params.get("repeats", "?"), bw=params.get("bw", "?"), delay=params.get("delay", "?"), queue=params.get("max_queue_size", "?"),
        epsilon=params.get("route_epsilon", "?"), stretch=params.get("stretch_cap", "?"), failure_repeats=params.get("failure_repeats", "?"),
        failure_duration=params.get("failure_duration", "?"), warmup=params.get("failure_warmup", "?"), ping_interval=params.get("ping_interval", "?"),
        topology_table=topo_md, throughput_table=tp_md, flow_goodput_table=flow_md, assignment_table=assignment_md, base_mean=fmt(base.get("mean_mbps"),2), base_sd=fmt(base.get("sd_mbps"),2),
        pff_mean=fmt(pff.get("mean_mbps"),2), pff_sd=fmt(pff.get("sd_mbps"),2), delta=fmt(delta,2), delta_pct=fmt(delta_pct,2),
        diagnostics_table=diag_md, c1_backup_pct=fmt(100*float(pff_diag["fraction_groups_with_backup"]),1),
        c1_route_coverage=fmt(100*float(pff_diag["single_link_local_backup_coverage"]),1),
        ff_byte_min=min(ff_bytes) if ff_bytes else "—", ff_byte_max=max(ff_bytes) if ff_bytes else "—",
        recovery_rows=len(recs), route_table=route_md,
    )
    write_text(report_path, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="data/raw/pff_main", help="Directory containing pff_main raw outputs")
    parser.add_argument("--output", default="derived", help="Output directory for tables, figures, and report")
    args = parser.parse_args()
    input_dir = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()
    figure_dir = output_dir / "figures"
    table_dir = output_dir / "tables"

    manifest, topology, throughput, flow_rows, failure, diag_raw, assignments, execution, edges = load_data(input_dir)
    G, plane_graphs, edge_plane, topology_rows = topology_audit(topology, edges)

    # Preserve raw diagnostic values as numeric types for derived outputs.
    diag = []
    for r in diag_raw:
        diag.append({
            "class": int(r["class"]),
            "forwarding_states": int(r["forwarding_states"]),
            "groups_with_multiple_buckets": int(r["groups_with_multiple_buckets"]),
            "fraction_groups_with_backup": float(r["fraction_groups_with_backup"]),
            "total_buckets": int(r["total_buckets"]),
            "mean_buckets_per_group": float(r["mean_buckets_per_group"]),
            "max_buckets_in_group": int(r["max_buckets_in_group"]),
            "route_edges_over_all_ordered_pairs": int(r["route_edges_over_all_ordered_pairs"]),
            "route_edges_with_local_potential_backup": int(r["route_edges_with_local_potential_backup"]),
            "single_link_local_backup_coverage": float(r["single_link_local_backup_coverage"]),
            "single_link_backup_cases_checked": int(r["single_link_backup_cases_checked"]),
            "backup_stretch_mean": float(r["backup_stretch_mean"]),
            "backup_stretch_p95": float(r["backup_stretch_p95"]),
            "backup_stretch_max": float(r["backup_stretch_max"]),
        })
    throughput_rows, paired_rows = throughput_tables(throughput)
    flow_stats_rows = flow_goodput_tables(flow_rows)
    failure_rows = failure_tables(failure)
    route_rows = route_plane_rows(manifest, edge_plane)

    write_outputs(table_dir, manifest, topology, throughput_rows, paired_rows, flow_stats_rows, failure_rows, diag, route_rows, topology_rows, assignments)
    make_figures(figure_dir, throughput_rows, paired_rows, flow_rows, diag, failure_rows, G, edge_plane, route_rows)
    build_report(output_dir / "RESULTS_AUDIT.md", manifest, topology_rows, throughput_rows, paired_rows, flow_stats_rows, diag, failure_rows, route_rows, assignments)

    print("Analysis complete")
    print("Raw input:", input_dir)
    print("Derived output:", output_dir)
    print("Throughput policies:", len(throughput_rows), "; repetitions per policy:", len(throughput) // max(1, len(throughput_rows)))
    print("Failure rows:", len(failure_rows), "; OVS link-down observed:", sum(str(r['link_down_seen_by_ovs']).lower() == 'true' for r in failure_rows))
    print("Figures:", len(list(figure_dir.glob('*.png'))), "PNG +", len(list(figure_dir.glob('*.pdf'))), "PDF")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Summarize Experiment 2C metrics and non-duplicated timing components."""
from __future__ import annotations

import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path

METRICS = (
    "mean_hops", "mean_stretch_union", "p95_route_hops", "p95_stretch_union",
    "mean_plane_transitions", "mean_planes_used", "distinct_path_fraction",
    "mean_edge_jaccard", "edge_disjoint_pair_fraction",
)
TIMES = (
    "potential_precompute_seconds", "successor_index_build_seconds",
    "arborescence_build_seconds", "strict_arborescence_build_seconds",
    "route_generation_seconds", "validation_seconds",
)


def finite_values(items: list[dict[str, str]], key: str) -> list[float]:
    values: list[float] = []
    for item in items:
        raw = item.get(key, "")
        if raw in ("", None):
            continue
        value = float(raw)
        if math.isfinite(value):
            values.append(value)
    return values


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    if not rows:
        print(f"No rows for {path.name}; skipped")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("result_dir")
    args = parser.parse_args()
    directory = Path(args.result_dir)

    metric_path = directory / "target_metrics.csv"
    if not metric_path.exists():
        raise SystemExit(f"Missing {metric_path}")

    groups: dict[tuple[int, int, int, str], list[dict[str, str]]] = defaultdict(list)
    with metric_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            key = (int(row["n"]), int(row["trial"]), int(row["m"]), row["algorithm"])
            groups[key].append(row)

    replicate_rows: list[dict[str, object]] = []
    for (n, trial, m, algorithm), items in sorted(groups.items()):
        row: dict[str, object] = {
            "n": n, "trial": trial, "m": m, "algorithm": algorithm,
            "targets": len(items),
            "routes": sum(int(float(item.get("route_count", 0) or 0)) for item in items),
        }
        for metric in METRICS:
            values = finite_values(items, metric)
            row[metric] = statistics.fmean(values) if values else ""
        for timing in ("route_generation_seconds", "validation_seconds"):
            values = finite_values(items, timing)
            row[timing] = sum(values)
        replicate_rows.append(row)

    replicate_path = directory / "replicate_summary.csv"
    write_csv(replicate_path, replicate_rows)

    timing_path = directory / "timing_metrics.csv"
    if timing_path.exists():
        timing_groups: dict[tuple[int, int, str], list[dict[str, str]]] = defaultdict(list)
        with timing_path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                timing_groups[(int(row["n"]), int(row["trial"]), row["algorithm"])].append(row)
        timing_rows: list[dict[str, object]] = []
        for (n, trial, component), items in sorted(timing_groups.items()):
            row = {"n": n, "trial": trial, "component": component, "records": len(items)}
            for timing in TIMES:
                values = finite_values(items, timing)
                row[timing] = sum(values)
            timing_rows.append(row)
        timing_summary = directory / "timing_summary.csv"
        write_csv(timing_summary, timing_rows)
        print(f"Wrote {timing_summary}")

    arb_path = directory / "arborescence_diagnostics.csv"
    if arb_path.exists():
        arb_groups: dict[tuple[int, int, str, int, int], list[dict[str, str]]] = defaultdict(list)
        with arb_path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                key = (int(row["n"]), int(row["trial"]), row["policy"],
                       int(row["route_class"]), int(row["plane"]))
                arb_groups[key].append(row)
        arb_rows: list[dict[str, object]] = []
        for (n, trial, policy, route_class, plane), items in sorted(arb_groups.items()):
            arb_rows.append({
                "n": n, "trial": trial, "policy": policy,
                "route_class": route_class, "plane": plane, "destinations": len(items),
                "mean_reused_edges": statistics.fmean(float(x["reused_edges_vs_previous_planes"]) for x in items),
                "mean_reused_edge_fraction": statistics.fmean(float(x["reused_edge_fraction"]) for x in items),
                "mean_fallback_nodes": statistics.fmean(float(x["fallback_nodes"]) for x in items),
                "tree_disjoint_share": statistics.fmean(float(x["edge_disjoint_from_previous_planes"] in ("True", "true", "1")) for x in items),
            })
        arb_summary = directory / "arborescence_summary.csv"
        write_csv(arb_summary, arb_rows)
        print(f"Wrote {arb_summary}")

    print(f"Wrote {replicate_path} ({len(replicate_rows)} graph-trial rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

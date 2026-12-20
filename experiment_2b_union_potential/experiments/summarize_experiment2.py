#!/usr/bin/env python3
"""Summarize Experiment 2 using graph trials as independent replicates."""

from __future__ import annotations

import argparse
import csv
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from scipy.stats import t as student_t

PAIR_METRICS = [
    "mean_route_over_planes",
    "mean_hash_selected_route_hops",
    "p95_hash_selected_route_hops",
    "mean_best_plane_route_hops_oracle",
    "mean_shortest_path_within_plane",
    "mean_best_plane_shortest_path",
    "mean_pfj_union_shortest_path",
    "mean_conventional_rrg_shortest_path",
    "mean_hash_selected_stretch_vs_pfj_union",
    "p95_hash_selected_stretch_vs_pfj_union",
    "mean_best_plane_stretch_vs_pfj_union_oracle",
    "mean_hash_selected_stretch_vs_selected_plane",
    "edge_disjoint_route_fraction",
]

PLANE_METRICS = [
    "mean_mppr_hops",
    "median_mppr_hops",
    "p95_mppr_hops",
    "max_mppr_hops",
    "mean_shortest_plane_hops",
    "mean_shortest_pfj_union_hops",
    "mean_conventional_rrg_hops",
    "mean_stretch_vs_plane_shortest",
    "p95_stretch_vs_plane_shortest",
    "mean_stretch_vs_pfj_union_shortest",
    "p95_stretch_vs_pfj_union_shortest",
    "mean_initial_potential",
    "mean_hops_over_initial_potential",
]


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise RuntimeError(f"No summary rows to write to {path}.")
    fields = list(rows[0])
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def summarize_values(values: list[float]) -> dict[str, float | int | None]:
    n = len(values)
    avg = statistics.fmean(values)
    sd = statistics.stdev(values) if n > 1 else 0.0
    se = sd / (n**0.5) if n else 0.0
    if n > 1:
        half = float(student_t.ppf(0.975, n - 1)) * se
    else:
        half = None
    return {
        "replicates": n,
        "mean": avg,
        "sd_between_graphs": sd,
        "se_between_graphs": se,
        "ci95_low": avg - half if half is not None else None,
        "ci95_high": avg + half if half is not None else None,
    }


def summarize_table(
    rows: list[dict[str, str]],
    *,
    group_keys: list[str],
    metrics: list[str],
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, ...], dict[str, list[float]]] = defaultdict(
        lambda: {metric: [] for metric in metrics}
    )
    for row in rows:
        key = tuple(row[name] for name in group_keys)
        for metric in metrics:
            if row.get(metric, "") != "":
                groups[key][metric].append(float(row[metric]))

    output: list[dict[str, Any]] = []
    for key in sorted(groups, key=lambda values: tuple(int(v) if v.isdigit() else v for v in values)):
        out: dict[str, Any] = dict(zip(group_keys, key))
        for metric, values in groups[key].items():
            stats = summarize_values(values)
            for stat_name, stat_value in stats.items():
                out[f"{metric}_{stat_name}"] = stat_value
        output.append(out)
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results_dir", help="Experiment 2 output directory.")
    args = parser.parse_args()
    results_dir = Path(args.results_dir)
    pair_path = results_dir / "pair_summary.csv"
    plane_path = results_dir / "per_plane_metrics.csv"
    if not pair_path.exists() or not plane_path.exists():
        raise SystemExit("Expected pair_summary.csv and per_plane_metrics.csv in results_dir.")

    pair_rows = read_csv(pair_path)
    pair_summary = summarize_table(
        pair_rows,
        group_keys=["n", "m"],
        metrics=PAIR_METRICS,
    )
    write_csv(results_dir / "summary_metrics.csv", pair_summary)

    # Average the plane-specific replicate summaries within each graph trial
    # first. This avoids treating planes from the same PFJ sample as independent.
    plane_rows = read_csv(plane_path)
    replicate_groups: dict[tuple[str, str, str], list[dict[str, str]]] = defaultdict(list)
    for row in plane_rows:
        replicate_groups[(row["n"], row["trial"], row["m"])].append(row)

    per_graph_plane_rows: list[dict[str, Any]] = []
    for (n, trial, m), records in replicate_groups.items():
        item: dict[str, Any] = {"n": n, "trial": trial, "m": m}
        item["planes_in_graph_average"] = len(records)
        for metric in PLANE_METRICS:
            values = [float(record[metric]) for record in records]
            item[metric] = statistics.fmean(values)
        per_graph_plane_rows.append(item)

    plane_summary = summarize_table(
        [{key: str(value) for key, value in row.items()} for row in per_graph_plane_rows],
        group_keys=["n", "m"],
        metrics=PLANE_METRICS,
    )
    write_csv(results_dir / "per_plane_summary.csv", plane_summary)

    print(f"Wrote {results_dir / 'summary_metrics.csv'}")
    print(f"Wrote {results_dir / 'per_plane_summary.csv'}")
    print("Confidence intervals use independent graph trials as replicates.")
    print("Do not treat source-destination pairs within one graph as independent replicates.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

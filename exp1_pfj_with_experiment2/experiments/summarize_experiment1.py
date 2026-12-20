#!/usr/bin/env python3
"""Summarize Experiment 1 CSV rows by topology family and network size."""

from __future__ import annotations

import argparse
import csv
import math
from collections import defaultdict
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="Input topology_metrics.csv")
    parser.add_argument("--output", default="summary_metrics.csv", help="Output CSV path")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    groups: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    with input_path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            groups[(row["n"], row["topology_family"])].append(row)

    excluded = {
        "topology_family", "plane_id", "n", "degree", "planes", "factor_degree",
        "trial", "seed", "connected", "regular", "component_count",
        "degree_min", "degree_max", "distance_sources_sampled", "bisection_restarts",
        "bisection_successful_restarts", "bisection_error",
    }
    metric_names = sorted(
        {
            key
            for rows in groups.values()
            for row in rows
            for key, value in row.items()
            if key not in excluded and value not in ("", None)
        }
    )

    result_rows: list[dict[str, str | int | float]] = []
    for (n, family), rows in sorted(groups.items(), key=lambda item: (int(item[0][0]), item[0][1])):
        result: dict[str, str | int | float] = {
            "n": int(n),
            "topology_family": family,
            "samples": len(rows),
        }
        for metric in metric_names:
            values: list[float] = []
            for row in rows:
                value = row.get(metric, "")
                if value in ("", None):
                    continue
                try:
                    number = float(value)
                except ValueError:
                    continue
                if math.isfinite(number):
                    values.append(number)
            if values:
                mean = sum(values) / len(values)
                variance = sum((x - mean) ** 2 for x in values) / (len(values) - 1) if len(values) > 1 else 0.0
                result[f"{metric}_mean"] = mean
                result[f"{metric}_std"] = math.sqrt(variance)
        result_rows.append(result)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for row in result_rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(result_rows)

    print(f"Summary written to: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

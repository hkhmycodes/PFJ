#!/usr/bin/env python3
"""Experiment 1: compare conventional RRG, Walecki PFJ, and random-factor PFJ."""

from __future__ import annotations

import argparse
import csv
import json
import platform
import sys
from pathlib import Path
from typing import Any

import networkx as nx
import numpy as np
import scipy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pfj.graphs import (  # noqa: E402
    generate_conventional_rrg,
    generate_random_disjoint_factor_pfj,
    generate_walecki_pfj,
    verify_factorization,
)
from pfj.metrics import graph_metrics  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="50,100,200,500", help="Comma-separated switch counts.")
    parser.add_argument("--degree", type=int, default=6, help="Total physical degree d.")
    parser.add_argument("--planes", type=int, default=2, help="Number of PFJ factors K.")
    parser.add_argument("--repeats", type=int, default=20, help="Independent samples per N and family.")
    parser.add_argument("--seed", type=int, default=20261217, help="Master seed.")
    parser.add_argument("--source-samples", type=int, default=50, help="Sources for sampled mean distance.")
    parser.add_argument("--exact-diameter-limit", type=int, default=250, help="Exact diameter threshold.")
    parser.add_argument("--edge-connectivity-limit", type=int, default=80, help="Exact edge-connectivity threshold.")
    parser.add_argument("--bisection-restarts", type=int, default=5, help="Kernighan-Lin restarts; best cut reported.")
    parser.add_argument("--max-factor-attempts", type=int, default=100_000, help="Proposal cap per random factor.")
    parser.add_argument("--skip-walecki", action="store_true", help="Skip Walecki diagnostic baseline.")
    parser.add_argument("--skip-plane-metrics", action="store_true", help="Do not calculate metrics for individual planes.")
    parser.add_argument("--out", default="results/experiment1_v2", help="Output directory.")
    return parser.parse_args()


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise RuntimeError(f"No rows produced for {path.name}.")
    fieldnames: list[str] = []
    for row in rows:
        for key in row:
            if key not in fieldnames:
                fieldnames.append(key)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _seed(master: int, n: int, trial: int, family_offset: int) -> int:
    # Stable deterministic seed derivation without depending on Python hash().
    return (master + n * 1_000_003 + trial * 10_007 + family_offset) % (2**32 - 1)


def _measure_graph(
    graph,
    *,
    family: str,
    n: int,
    degree: int,
    planes: int | str,
    q: int | str,
    trial: int,
    seed: int,
    args: argparse.Namespace,
    plane_id: int | str = "",
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "topology_family": family,
        "plane_id": plane_id,
        "n": n,
        "degree": degree,
        "planes": planes,
        "factor_degree": q,
        "trial": trial,
        "seed": seed,
    }
    row.update(
        graph_metrics(
            graph,
            seed=seed,
            source_samples=args.source_samples,
            exact_diameter_limit=args.exact_diameter_limit,
            edge_connectivity_limit=args.edge_connectivity_limit,
            bisection_restarts=args.bisection_restarts,
        )
    )
    return row


def main() -> int:
    args = parse_args()
    try:
        sizes = [int(item.strip()) for item in args.sizes.split(",") if item.strip()]
    except ValueError as exc:
        raise SystemExit(f"Invalid --sizes: {exc}") from exc

    if not sizes or any(n < 4 for n in sizes):
        raise SystemExit("--sizes must contain integers >= 4.")
    if args.planes < 1 or args.degree % args.planes:
        raise SystemExit("--degree must be divisible by --planes.")
    q = args.degree // args.planes
    if q < 3:
        raise SystemExit("Require factor degree q=degree/planes >= 3.")
    if args.repeats < 1 or args.source_samples < 1 or args.bisection_restarts < 1:
        raise SystemExit("repeats, source-samples, and bisection-restarts must be positive.")
    if args.max_factor_attempts < 1:
        raise SystemExit("--max-factor-attempts must be positive.")

    for n in sizes:
        if args.degree >= n:
            raise SystemExit(f"N={n} must be greater than total degree d={args.degree}.")
        if (n * args.degree) % 2:
            raise SystemExit(f"The union requires N*d even; invalid N={n}, d={args.degree}.")
        if (n * q) % 2:
            raise SystemExit(f"Each factor requires N*q even; invalid N={n}, q={q}.")

    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    topology_rows: list[dict[str, Any]] = []
    plane_rows: list[dict[str, Any]] = []
    factor_checks: list[dict[str, Any]] = []
    sampling_records: list[dict[str, Any]] = []

    for n in sizes:
        for trial in range(args.repeats):
            print(f"\n[N={n} trial={trial + 1}/{args.repeats}]", flush=True)

            # 1. Conventional Jellyfish baseline: connected d-regular graph.
            seed_rrg = _seed(args.seed, n, trial, 101)
            print("  generating Conventional_RRG...", flush=True)
            rrg = generate_conventional_rrg(n, args.degree, seed_rrg)
            topology_rows.append(
                _measure_graph(
                    rrg,
                    family="Conventional_RRG",
                    n=n,
                    degree=args.degree,
                    planes="",
                    q="",
                    trial=trial,
                    seed=seed_rrg,
                    args=args,
                )
            )

            # 2. Walecki-based PFJ is retained as a diagnostic construction baseline.
            if not args.skip_walecki:
                seed_walecki = _seed(args.seed, n, trial, 202)
                print("  generating Walecki_PFJ...", flush=True)
                walecki, walecki_planes = generate_walecki_pfj(
                    n=n, k=args.planes, q=q, seed=seed_walecki
                )
                check = verify_factorization(walecki, walecki_planes, q)
                factor_checks.append(
                    {
                        "topology_family": "Walecki_PFJ",
                        "trial": trial,
                        "seed": seed_walecki,
                        **check,
                    }
                )
                topology_rows.append(
                    _measure_graph(
                        walecki,
                        family="Walecki_PFJ_union",
                        n=n,
                        degree=args.degree,
                        planes=args.planes,
                        q=q,
                        trial=trial,
                        seed=seed_walecki,
                        args=args,
                    )
                )
                if not args.skip_plane_metrics:
                    for plane_id, plane in enumerate(walecki_planes):
                        plane_rows.append(
                            _measure_graph(
                                plane,
                                family="Walecki_PFJ_plane",
                                n=n,
                                degree=q,
                                planes=args.planes,
                                q=q,
                                trial=trial,
                                seed=seed_walecki + plane_id + 1,
                                args=args,
                                plane_id=plane_id,
                            )
                        )

            # 3. Random-factor PFJ: independently proposed factors, conditioned
            #    sequentially on connectivity and edge-disjointness.
            seed_random_factors = _seed(args.seed, n, trial, 303)
            print("  generating RandomFactors_PFJ (sequential rejection)...", flush=True)
            random_pfj, random_planes, sampler_stats = generate_random_disjoint_factor_pfj(
                n=n,
                k=args.planes,
                q=q,
                seed=seed_random_factors,
                max_attempts_per_factor=args.max_factor_attempts,
            )
            check = verify_factorization(random_pfj, random_planes, q)
            factor_checks.append(
                {
                    "topology_family": "RandomFactors_PFJ",
                    "trial": trial,
                    "seed": seed_random_factors,
                    **check,
                    **sampler_stats,
                }
            )
            sampling_records.append(
                {
                    "n": n,
                    "trial": trial,
                    "seed": seed_random_factors,
                    **sampler_stats,
                }
            )
            topology_rows.append(
                _measure_graph(
                    random_pfj,
                    family="RandomFactors_PFJ_union",
                    n=n,
                    degree=args.degree,
                    planes=args.planes,
                    q=q,
                    trial=trial,
                    seed=seed_random_factors,
                    args=args,
                )
            )
            if not args.skip_plane_metrics:
                for plane_id, plane in enumerate(random_planes):
                    plane_rows.append(
                        _measure_graph(
                            plane,
                            family="RandomFactors_PFJ_plane",
                            n=n,
                            degree=q,
                            planes=args.planes,
                            q=q,
                            trial=trial,
                            seed=seed_random_factors + plane_id + 1,
                            args=args,
                            plane_id=plane_id,
                        )
                    )

    topology_path = out_dir / "topology_metrics.csv"
    checks_path = out_dir / "factorization_checks.json"
    sampling_path = out_dir / "random_factor_sampling_stats.json"
    manifest_path = out_dir / "run_manifest.json"
    _write_csv(topology_path, topology_rows)
    if plane_rows:
        _write_csv(out_dir / "plane_metrics.csv", plane_rows)
    checks_path.write_text(json.dumps(factor_checks, indent=2), encoding="utf-8")
    sampling_path.write_text(json.dumps(sampling_records, indent=2), encoding="utf-8")

    manifest = {
        "experiment": "Experiment 1 v2: conventional RRG vs Walecki PFJ vs random-factor PFJ",
        "software": {
            "python": platform.python_version(),
            "networkx": nx.__version__,
            "numpy": np.__version__,
            "scipy": scipy.__version__,
        },
        "topology_model": {
            "total_degree_d": args.degree,
            "number_of_factors_K": args.planes,
            "factor_degree_q": q,
            "identity": "d = K*q; all factors span the same N vertices; factors are pairwise edge-disjoint and connected.",
        },
        "families": [
            "Conventional_RRG",
            "Walecki_PFJ_union (unless skipped)",
            "RandomFactors_PFJ_union",
        ],
        "random_factor_sampling": {
            "method": "Sequential rejection sampling. For each factor, propose a connected q-regular graph with NetworkX random_regular_graph; reject if any edge is already used by an earlier factor.",
            "dependence_note": "Proposals are generated independently, but accepted factors are conditionally dependent because of the edge-disjointness constraint.",
            "distribution_note": "We do not claim exact uniform sampling over all ordered connected edge-disjoint factor tuples. The proposal distribution and rejection procedure are recorded for reproducibility.",
            "max_attempts_per_factor": args.max_factor_attempts,
        },
        "walecki_note": "The Walecki family is retained only as a diagnostic construction-based comparator; random relabelling does not remove its structural construction bias.",
        "sizes": sizes,
        "repeats": args.repeats,
        "master_seed": args.seed,
        "source_samples": args.source_samples,
        "exact_diameter_limit": args.exact_diameter_limit,
        "edge_connectivity_limit": args.edge_connectivity_limit,
        "bisection_restarts": args.bisection_restarts,
        "metric_notes": {
            "avg_shortest_path_sampled": "For each sampled source, mean distance to all other vertices; then averaged over sampled sources.",
            "diameter_exact": "Exact diameter only when N <= exact_diameter_limit.",
            "diameter_sampled_lower_bound": "Maximum eccentricity among sampled sources; a lower bound, not an estimate.",
            "bisection_cut_edges_heuristic": "Best cut over bisection_restarts Kernighan-Lin runs; heuristic, not certified optimal bisection.",
            "normalized_laplacian_lambda2": "Second eigenvalue of normalized Laplacian; a spectral connectivity proxy, not exact edge expansion.",
            "edge_connectivity_exact": "Exact global edge connectivity only when N <= edge_connectivity_limit.",
            "transitivity": "Global clustering/transitivity, included as a diagnostic for structural artifacts.",
        },
        "files": [
            topology_path.name,
            "plane_metrics.csv" if plane_rows else None,
            checks_path.name,
            sampling_path.name,
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print("\nExperiment 1 v2 completed.")
    print(f"Topology metrics: {topology_path}")
    if plane_rows:
        print(f"Plane metrics:    {out_dir / 'plane_metrics.csv'}")
    print(f"Factor checks:    {checks_path}")
    print(f"Sampler stats:    {sampling_path}")
    print(f"Manifest:         {manifest_path}")
    print("These outputs are measurements, not an interpretation or a claim of superiority.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

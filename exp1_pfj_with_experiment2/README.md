# Experiment 1 v2 — Conventional Jellyfish vs. Factorized Jellyfish

This experiment compares three topology families under the same node count and
physical degree:

1. **Conventional_RRG** — a connected random `d`-regular graph, used as the
   conventional Jellyfish-style baseline.
2. **Walecki_PFJ** — the earlier construction-based PFJ generator, retained as
   a diagnostic family because the first experiment indicated that its strong
   construction structure can affect topology quality.
3. **RandomFactors_PFJ** — the revised PFJ generator. It sequentially proposes
   connected random `q`-regular spanning factors and rejects a factor if it
   shares any edge with a previously accepted factor.

For all PFJ families, `d = K*q`. Every accepted factor spans the same `N`
vertices, is connected and `q`-regular, and is edge-disjoint from the other
factors. Their union is therefore a simple `d`-regular graph.

## Important sampling qualification

For `RandomFactors_PFJ`, proposals for different factors are generated using
independent pseudorandom seeds, but accepted factors are **not independent**:
subsequent factors are conditioned on having no edge in common with earlier
factors. The implementation uses sequential rejection sampling. We do not
claim that the resulting samples are exactly uniform over all ordered tuples
of connected, edge-disjoint regular factors. The manifest records proposal
counts and rejection counts so that this sampling behavior can be reported.

`Walecki_PFJ` is not a random-regular baseline. It is kept only to diagnose the
construction bias of the earlier generator. Random relabelling does not remove
the structural constraints of a Walecki decomposition.

The experiment compares ensembles; it does not establish that the PFJ union
has the same probability distribution as a conventional random `d`-regular
graph.

## Requirements

Python 3.10 or newer is recommended. The code uses NetworkX, NumPy, SciPy, and
pytest. Python 3.14 may require current wheels of NumPy and SciPy.

### Windows CMD installation

From the `exp1_pfj` directory:

```cmd
python -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Run tests

```cmd
set PYTHONPATH=src
python -m pytest -q
```

### Small smoke run

```cmd
python experiments\run_experiment1.py --sizes 50,100 --degree 6 --planes 2 --repeats 2 --source-samples 20 --bisection-restarts 2 --out results\smoke
```

### Main comparison

Use at least 20 independent samples per size for the first substantive run.
For a stronger paper-quality comparison, use 30 or more if runtime allows.

```cmd
python experiments\run_experiment1.py --sizes 50,100,200,500 --degree 6 --planes 2 --repeats 20 --source-samples 50 --exact-diameter-limit 250 --edge-connectivity-limit 80 --bisection-restarts 5 --out results\experiment1_v2
```

Summarize the graph-level measurements:

```cmd
python experiments\summarize_experiment1.py results\experiment1_v2\topology_metrics.csv --output results\experiment1_v2\summary_metrics.csv
```

The runner inserts `src` into Python's module search path, so the run command
works without setting `PYTHONPATH`. Setting it is useful for pytest.

## Metrics and interpretation

- `connected`, `component_count`, degree statistics: exact structural checks.
- `avg_shortest_path_sampled`: for each sampled source, mean distance to all
  other vertices, then averaged over sampled sources. If all sources are
  sampled, this equals the exact graph average shortest-path length.
- `diameter_exact`: exact diameter only for `N <= --exact-diameter-limit`.
- `diameter_sampled_lower_bound`: maximum eccentricity among sampled sources;
  this is a lower bound, not an estimate of the diameter.
- `bisection_cut_edges_heuristic`: best cut found over several independent
  Kernighan–Lin restarts. It is a heuristic upper bound on minimum bisection,
  not an exact minimum-bisection result. The same restart budget is applied to
  all graph families.
- `normalized_laplacian_lambda2`: second eigenvalue of the normalized
  Laplacian; a spectral connectivity proxy, not the exact edge expansion.
- `transitivity`: global clustering coefficient, included as a structural
  diagnostic for construction artifacts.
- `edge_connectivity_exact`: exact global edge connectivity only for
  `N <= --edge-connectivity-limit`.

The experiment writes:

- `topology_metrics.csv` — union graph measurements for all three families.
- `plane_metrics.csv` — measurements for each PFJ plane.
- `factorization_checks.json` — exact structural validation of the PFJ factors.
- `random_factor_sampling_stats.json` — proposals and rejection counts for
  the random-factor sampler.
- `run_manifest.json` — parameters, software versions, sampling notes, and
  metric definitions.

## Recommended interpretation protocol

1. First verify every sample passes the exact factorization checks.
2. Compare `RandomFactors_PFJ_union` with `Conventional_RRG` on average
   shortest path, spectral gap, bisection heuristic, transitivity, and exact
   diameter where available.
3. Keep `Walecki_PFJ_union` as a diagnostic comparator; do not treat it as a
   representative random PFJ ensemble.
4. Report means and standard deviations across graph samples. Do not infer
   equivalence from a small numerical difference; use confidence intervals or
   a suitable statistical test in the paper analysis.
5. Report the rejection effort. If acceptance becomes prohibitively low for a
   parameter set, that is a generator scalability limitation, not a result to
   hide or silently work around.

## Current scope and non-claims

This experiment does not implement MPPR forwarding, Mininet, or factor-
preserving incremental growth. It does not prove that PFJ has better topology
quality than conventional Jellyfish. It only evaluates whether the revised
random-factor construction can produce valid factors and how the resulting
union compares structurally with conventional random regular graphs.


## Experiment 2 — MPPR route quality

See `README_EXPERIMENT2.md` for the route-quality experiment, its Windows
commands, outputs, and interpretation notes. The full scientific protocol is
in `EXPERIMENT_2_PROTOCOL.md`.

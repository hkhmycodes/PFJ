# Experiment 2 — MPPR Route Quality

This is an add-on to Experiment 1 v2. It uses the same topology generators,
parameter definitions, and deterministic seed derivation.

## Installation

Run from the project root (`exp1_pfj`):

```cmd
python -m pip install -r requirements.txt
```

## Quick test

```cmd
python -m pytest -q
```

The project configures `src` as the pytest import path, so no manual
`PYTHONPATH` setting is needed for tests.

## Smoke run

```cmd
python experiments\run_experiment2.py --sizes 50 --degree 6 --planes 2 --m-values 1,2,4 --repeats 1 --source-samples 5 --out results\experiment2_smoke
```

## Main run

```cmd
python experiments\run_experiment2.py --sizes 50,100,200,500 --degree 6 --planes 2 --m-values 1,2,4,8 --repeats 20 --source-samples 50 --out results\experiment2
```

## Summarize across independent graph trials

```cmd
python experiments\summarize_experiment2.py results\experiment2
```

The summary script produces `summary_metrics.csv` and
`per_plane_summary.csv`. Confidence intervals use graph trials as independent
replicates, not individual source-destination pairs.

To save every sampled source-destination route record (this can create a large
CSV), append `--save-pairs` to the run command.

## What is being measured?

For each PFJ plane, the runner builds up to eight randomized BFS spanning trees
with distinct roots. For each destination it computes the nested potentials

`Phi_m(v,t) = min_{j <= m} d_Tj(v,t)`

for `m` in `{1,2,4,8}`. Forwarding uses strict potential descent and selects a
minimum-potential neighbor, with a stable flow-specific tie-break.

The code checks every route for loop freedom, plane membership, strict
potential descent, and the initial-potential hop bound. For every sampled
source-destination pair, it also checks that routes produced in different
planes are edge-disjoint.

The baselines are exact shortest paths in the same plane and in the PFJ union.
A conventional RRG is generated using the same seed offset as Experiment 1 v2
and is reported as a topology-level reference. Since it is a different graph,
its distances are not used as per-pair stretch denominators.

See `EXPERIMENT_2_PROTOCOL.md` for the hypotheses, mathematical basis,
experimental design, and interpretation cautions.

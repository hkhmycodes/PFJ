# PFJ–MPPR: Efficient Union-Potential Routing Investigation

This project investigates ways to improve Union-Potential MPPR with explicit attention to route quality, forwarding speed, and per-switch state.

## Main finding and recommended candidate

The most deployment-oriented variant is **multi-class potential-arborescence forwarding**:

- For each destination and route class `c`, use the plane potential `Phi_(c mod K)`.
- Each switch selects one physical neighbor in the PFJ union whose potential is strictly smaller.
- Build a destination-rooted in-arborescence (one next hop per switch and class).
- A flow is assigned a route class, for example by hashing its 5-tuple. The class remains fixed for the flow.
- Each forwarding hop becomes one FIB lookup; no per-packet search over descending neighbors is needed.

The strict potential decrease proves loop freedom and delivery for every fixed route class. Edge reuse between different arborescences is discouraged greedily, not guaranteed to be zero.

## Included routing policies

- `union_steepest`: very short routes, but often high overlap.
- `union_flow_hash`: chooses among all descending union neighbors using a flow-stable hash.
- `union_edge_repulsion`: builds paths per source-destination pair and penalizes previously used edges.
- `plane_indexed_union`: each flow keeps a plane-specific potential but may use any descending edge in the union.
- `plane_indexed_repulsion`: plane-indexed potentials plus per-pair edge-reuse penalties.
- `plane_arborescence_c2/c4/c8`: 2, 4, or 8 precomputed route-class arborescences per destination. Classes cycle through plane-specific potentials; all physical union edges are eligible if they decrease the class potential.
- `plane_arborescence_strict_c2`: two classes that prefer unused descending edges whenever available. This is a stricter greedy variant, not a global edge-disjointness guarantee.

## Install and test (Windows CMD)

Use the same Python/NetworkX versions when exact graph replay is required. The uploaded Experiment 2 manifest used Python 3.14.7 and NetworkX 3.7. This code was locally tested with Python 3.13.5 and NetworkX 3.6.1; the implementation uses standard NetworkX APIs, but run the tests in your own environment before the full run.

```cmd
python -m pip install -r requirements.txt
set PYTHONPATH=src
python -m pytest -q
```

## Smoke test

Use eight flows per source-destination pair so all eight arborescence classes are exercised:

```cmd
python experiments\run_experiment2c.py --sizes 50 --degree 6 --planes 2 --m-values 1,2,4,8 --arborescence-classes 2,4,8 --repeats 2 --source-samples 5 --destination-samples 0 --flows-per-pair 8 --edge-penalty 6 --out results\experiment2c_smoke
python experiments\summarize_experiment2c.py results\experiment2c_smoke
```

## N=500 pilot

```cmd
python experiments\run_experiment2c.py --sizes 500 --degree 6 --planes 2 --m-values 8 --arborescence-classes 2,4,8 --repeats 1 --source-samples 20 --destination-samples 100 --flows-per-pair 8 --edge-penalty 6 --out results\pilot_n500
python experiments\summarize_experiment2c.py results\pilot_n500
```

This is a pilot only. Publication-level comparisons require multiple independent graph trials and confidence intervals computed at the graph-trial level.

## Outputs

- `target_metrics.csv`: route-quality and route-generation metrics by graph trial, destination, m, and policy.
- `route_integrity.csv`: strict-potential, endpoint, physical-edge and loop checks.
- `timing_metrics.csv`: shared precomputation and per-policy routing/validation times.
- `timing_summary.csv`: non-duplicated timing totals by graph trial and component.
- `arborescence_diagnostics.csv`: per-class edge reuse and strict-avoid fallback counts.
- `arborescence_summary.csv`: aggregate reuse/fallback statistics per route class.
- `arborescence_summary.csv`: aggregated arborescence diagnostics.
- `sampling_stats.csv`: PFJ factor-sampling attempts/rejections.
- `tree_manifest.csv`: BFS reference-tree roots and seeds.
- `checkpoint.json`: last completed destination and run state.
- `replicate_summary.csv`: destination metrics aggregated within independent graph trials.

## Complexity and deployment caveats

For a destination and `C` route classes:

- Potential construction: `O(K*m*N)` using tree traversals.
- Successor-list compilation (needed by dynamic route policies): `O((K+1)*E)` per destination and m.
- Arborescence construction: `O(C*E)` per destination and m.
- Installed state: `C` next-hop entries per destination at each switch, i.e. `O(C*R)` entries per switch for `R` destination prefixes.
- Data-plane forwarding: one route-class FIB lookup per hop, `O(1)` decision work per hop.

This is not yet a proof that the full control plane asymptotically dominates Link-State. Potential distribution, route-class state, FIB updates, and route-class header/metadata must all be counted. The current Python runner is an algorithmic evaluator, not a packet-level or hardware benchmark.

## Files

- `src/pfj/union_potential_fast.py`: compiled successors, route-repulsion and destination-rooted arborescences.
- `experiments/run_experiment2c.py`: comparative experiment runner.
- `experiments/summarize_experiment2c.py`: replicate-level and timing summaries.
- `experiments/benchmark_route_kernels.py`: microbenchmark for legacy vs compiled route selection.
- `tests/`: correctness tests.
- `docs/algorithm_notes.md`: mathematical guarantees and complexity.
- `docs/algorithm_improvement_investigation.md`: current investigation and pilot interpretation.

# LA-SPF-MPPR: selected routing revision

This package implements and screens **Load-Aware Shortest-Path-First MPPR (LA-SPF-MPPR)**, the recommended replacement for the current cyclic assignment of plane-potential routes.

## Why this revision

The original experiment selects a route class cyclically for every flow. The route class can impose a longer plane-potential path even when an equal-cost shortest path is available and even when the primary path is not congested. The new design separates route generation from route selection:

1. Class 0 is a destination-rooted shortest-path arborescence.
2. Classes 1--3 are destination-rooted weighted Dijkstra arborescences. Their edge weights prefer different PFJ planes and penalize edge reuse by earlier classes.
3. At flow setup, the ingress/controller chooses one class using predicted or reserved directed-link load, subject to a hard hop-stretch cap.
4. The chosen class remains fixed for the lifetime of the flow. There is no per-hop class switching.

The default screening parameters are `epsilon=1.5`, normal-operation `stretch_cap=1.25`, 90 Mbit/s estimated demand per flow, and 100 Mbit/s per directed link.

## Package contents

- `adaptive_mppr.py`: route generation, validation, path extraction, greedy load-aware flow-class selection, and route-load evaluation.
- `mppr_mininet_experiment_la_spf.py`: revised Mininet/OVS experiment. It compares Shortest Path, ECMP-4, original MPPR-4, and LA-SPF-MPPR-4.
- `screen_adaptive_mppr.py`: reproducible graph-level randomized traffic screen on the archived topology.
- `run_archived_workloads.py`: route-class assignments for the three archived Mininet traffic matrices.
- `input/`: the exact archived manifest, topology, original experiment script, and CSV files used for this investigation.
- `screen_results/`: raw rows and summaries from the 500-workload graph-level screen, single-link backup coverage, and screen manifest.
- `archived_assignment_results.csv`: predicted paths and classes for the original 18 flows.

## Reproduce graph-level screening

Use the NetworkX version recorded in `input/manifest.json` when reproducing exact route tie-breaking. The archived VM used NetworkX 3.1. The topology generator check aborts if the regenerated topology does not match `topology.json`.

```bash
python3 -m pip install networkx==3.1
python3 screen_adaptive_mppr.py --input input --out screen_results --trials 500
python3 run_archived_workloads.py --input input --out archived_assignment_results.csv
```

The screen uses 500 randomly generated traffic matrices on **one fixed 30-switch topology**. Each matrix contains six node-disjoint source-destination pairs. It is route-load analysis, not packet-level throughput evidence.

## Run the revised Mininet experiment

The manifest's original Mininet VM used Python 3.8.5 and NetworkX 3.1. Keep the same environment for topology reproducibility.

First validate without starting Mininet:

```bash
python3 mppr_mininet_experiment_la_spf.py \
  --validate-only --switches 30 --out validate_la_spf
```

Then run a small packet-level smoke test:

```bash
sudo mn -c
sudo python3 mppr_mininet_experiment_la_spf.py \
  --switches 30 \
  --flows 6 \
  --repeats 3 \
  --duration 8 \
  --ping-count 20 \
  --bw 100 \
  --delay 1ms \
  --max-queue-size 100 \
  --flow-demand-mbps 90 \
  --route-epsilon 1.5 \
  --stretch-cap 1.25 \
  --out la_spf_smoke
```

After the smoke test passes, use at least five repetitions and a 10-second throughput interval:

```bash
sudo mn -c
sudo python3 mppr_mininet_experiment_la_spf.py \
  --switches 30 \
  --flows 6 \
  --repeats 5 \
  --duration 10 \
  --ping-count 20 \
  --bw 100 \
  --delay 1ms \
  --max-queue-size 100 \
  --flow-demand-mbps 90 \
  --route-epsilon 1.5 \
  --stretch-cap 1.25 \
  --out la_spf_mppr_run
```

### Instrumentation changes in the revised runner

- The same source-destination pairs are used for all policies within a repetition.
- Policy execution order is randomized independently for each repetition.
- Queue size is explicitly configured on every `TCLink`.
- TCP throughput is measured without concurrent ping traffic.
- Idle RTT pings are performed after the throughput measurement.
- Receiver goodput, receiver bytes, sender retransmissions, selected class, actual installed path, hop count, and stretch are written per flow.
- FCT is deliberately omitted. It must be reintroduced only after sender/receiver byte-completion validation has been fixed.
- The manifest records route-generation and control-plane assumptions.

Outputs include `experiment_summary.csv`, `flow_results.csv`, `routing_diagnostics.csv`, `policy_execution_order.csv`, and `adaptive_class_assignments.csv`.

## Important interpretation

The algorithm is a controller-assisted, flow-setup policy. The selector needs an estimate of active/reserved load and flow demand. The class label is chosen at ingress and remains fixed end-to-end; it is not a distributed congestion-control protocol. The weighted trees are loop-free, but they are not guaranteed to be pairwise edge-disjoint. The reported backup-coverage figures are graph-level single-edge-failure screening, not measured failure restoration time.

No Mininet packet-level result for LA-SPF-MPPR has yet been produced. Do not replace the original measured throughput results in the article until the revised Mininet experiment has actually run and been checked.

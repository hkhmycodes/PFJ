# Controlled hotspot test for LA-SPF-MPPR

This bundle adds a fixed traffic matrix and an SPF-4 table-size control to the LA-SPF Mininet runner.

## Why this matrix

On the archived 30-switch PFJ topology (seed 20261219), with NetworkX 3.1 and the same graph construction order, the six pairs in `hotspot_pairs.csv` have node-disjoint endpoints but overlapping shortest paths. With six estimated 90 Mbit/s flows and 100 Mbit/s directed-link capacity, the unmodified SPF assignment has four over-capacity directed links and a maximum projected utilization of 1.8. The LA-SPF greedy selector chooses classes `[0, 0, 1, 0, 1, 0]`, avoids those overlaps, and retains hop stretch 1.0 in the offline route calculation.

This is an intentionally selected stress matrix, not a random workload sample. Its purpose is to test whether the load-aware selector is invoked and whether the routes it chooses improve measured packet performance.

## Contents

- `mppr_mininet_experiment_la_spf_stress.py`: revised Mininet runner.
- `adaptive_mppr.py`: LA-SPF route construction and class selection.
- `hotspot_pairs.csv`: fixed six-flow node-disjoint traffic matrix.

The runner adds `shortest_path_4`, a four-class SPF control that selects class 0 but preinstalls four shortest-path route tables. This matches the forwarding-rule count of the four-class algorithms and separates FIB-size effects from route-selection effects.

## Step 1: validate on the VM

Use the same topology seed and settings:

```bash
python3 mppr_mininet_experiment_la_spf_stress.py \
  --validate-only --switches 30 --seed 20261219 \
  --flows 6 --pairs-file hotspot_pairs.csv \
  --flow-demand-mbps 90 --bw 100 \
  --route-epsilon 1.5 --stretch-cap 1.25 \
  --out hotspot_validation
```

The preflight should report non-primary classes for at least some flows and no projected overload after selection. With the expected NetworkX 3.1 construction, the reference result is `[0, 0, 1, 0, 1, 0]`. If the assignments differ, inspect the printed paths and send the validation output before running Mininet.

## Step 2: run a smoke test

```bash
sudo mn -c
sudo python3 mppr_mininet_experiment_la_spf_stress.py \
  --switches 30 --seed 20261219 \
  --flows 6 --pairs-file hotspot_pairs.csv \
  --repeats 2 --duration 10 --ping-count 20 \
  --bw 100 --delay 1ms --max-queue-size 100 \
  --flow-demand-mbps 90 --route-epsilon 1.5 --stretch-cap 1.25 \
  --out hotspot_smoke
```

Check `adaptive_class_assignments.csv`: LA-SPF must actually select nonzero classes in this workload. Check `flow_results.csv` to confirm that class labels match the paths used and that throughput/retransmissions are recorded.

## Step 3: main controlled comparison

After the smoke test is valid, use at least five repetitions:

```bash
sudo mn -c
sudo python3 mppr_mininet_experiment_la_spf_stress.py \
  --switches 30 --seed 20261219 \
  --flows 6 --pairs-file hotspot_pairs.csv \
  --repeats 5 --duration 15 --ping-count 20 \
  --bw 100 --delay 1ms --max-queue-size 100 \
  --flow-demand-mbps 90 --route-epsilon 1.5 --stretch-cap 1.25 \
  --out hotspot_main
```

Five policies will be randomized in execution order:

1. `shortest_path`: one preinstalled shortest-path tree per destination.
2. `shortest_path_4`: four-class SPF forwarding-state control; class 0 used.
3. `ecmp4`: four shortest-path tie-break classes, cyclic assignment.
4. `mppr4`: original plane-potential MPPR, cyclic assignment.
5. `la_spf_mppr4`: load-aware class selection.

Use the same fixed pair matrix in each repetition. Repetitions on one topology are not independent topology samples; this experiment is a controlled stress test. Generalization still requires repeating over multiple independently generated topologies and suitable traffic matrices.

FCT remains intentionally disabled. The runner measures TCP throughput without concurrent ping, then records idle RTT separately.

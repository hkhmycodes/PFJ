# Reduced PFJ / MPPR Mininet Experiment

This package provides a compact packet-level validation of the proposed
Plane-Factorized Jellyfish (PFJ) topology and Multi-Plane Potential Routing
(MPPR) forwarding policy.

## What it compares

The script runs the same traffic-pair sets over three policies:

1. **Shortest path** — one deterministic shortest-path next hop per destination.
2. **ECMP-4** — four deterministic per-flow tie-break classes over the shortest-
   path next-hop DAG. It is an ECMP-style baseline, not an Open vSwitch `select`
   group implementation.
3. **MPPR-4** — four preinstalled destination-rooted forwarding arborescences.
   Each class uses one fixed plane potential, and every selected hop strictly
   decreases that potential. A soft edge-reuse penalty encourages different
   classes to use different physical links without overriding the progress rule.

The default topology has 30 OVS switches, one Linux host per switch, and degree
six: the union of two connected, edge-disjoint 3-regular factors. All switch links
are shaped to 100 Mbit/s with 1 ms one-way delay by default.

## Measurements

- Aggregate TCP throughput from simultaneous `iperf3` clients.
- 95th-percentile ping RTT while the TCP transfers are running.
- Completion time for a second, fixed-size TCP transfer (`--fct-mb`, 16 MiB by default).
- Maximum and mean-active directional inter-switch link utilization, derived
  from OpenFlow port byte counters.
- Offline routing diagnostics: mean hop count, mean stretch, route-class edge-
  disjoint fraction, and mean pairwise edge overlap (shared links divided by the shorter of the two paths).

The same source/destination pairs are reused across the three policies within
one repeat. The endpoints are disjoint within each traffic batch, avoiding
multiple iperf3 clients contending for the same host-side server process.

## Requirements

On an Ubuntu Linux VM (run the experiment inside the VM, not on Windows):

```bash
sudo apt update
sudo apt install -y mininet openvswitch-switch iperf3 iputils-ping python3-networkx
```

If your distribution does not package a sufficiently recent NetworkX, install
it in the Python environment used by Mininet. The script requires Python 3.10+
and NetworkX 2.8+; NetworkX 3.x is recommended.

Check that Mininet and OVS are available:

```bash
sudo mn --test pingall
ovs-ofctl --version
iperf3 --version
```

## First: validate without starting Mininet

```bash
python3 mppr_mininet_experiment.py --validate-only --switches 20 --out validation_20
```

This generates the graph, computes routes, verifies that every source reaches
every destination without a forwarding loop, and writes topology and routing
files. It does not require root or Mininet.

## Run a short smoke test

```bash
sudo python3 mppr_mininet_experiment.py \
  --switches 20 --flows 4 --repeats 1 --duration 5 \
  --ping-count 50 --fct-mb 8 --out smoke_test
```

## Recommended reduced experiment

```bash
sudo python3 mppr_mininet_experiment.py \
  --switches 30 --flows 6 --repeats 3 --duration 8 \
  --ping-count 80 --fct-mb 16 --bw 100 --delay 1ms \
  --seed 20261219 --out results_mininet_30
```

For a larger topology, try 50 switches after the 20- and 30-switch smoke tests
complete successfully. The graph uses two 3-regular factors, so the switch count
must be even. The default script currently expects four route classes.

## Output files

- `manifest.json` — parameters, software versions, topology and methodological notes.
- `topology.json` / `topology_edges.csv` — generated PFJ graph and factor membership.
- `routing_diagnostics.csv` — graph-level route stretch and path-diversity diagnostics.
- `experiment_summary.csv` — one row per policy and repeat.
- `flow_results.csv` — per-flow throughput, RTT samples summary, FCT and byte counts.

## Important interpretation limits

This is a Mininet/OVS emulation, not a hardware-switch benchmark. The forwarding
entries are computed centrally/offline and installed as static OpenFlow 1.3
rules. Consequently, the experiment validates packet forwarding under the
chosen policies; it does **not** measure a distributed control plane, route
convergence, controller scalability, or failure recovery.

The ECMP-4 baseline is a reproducible software approximation: each route class
selects among equal-cost shortest-path successors. It is not a native OVS
`select` group. This keeps the policy comparison deterministic and avoids
mixing route-computation differences with switch-specific group-hash behavior.

The MPPR edge-reuse penalty is deliberately soft. The guaranteed property is
loop-free delivery within a consistent installed route epoch, because every
hop strictly decreases a fixed nonnegative integer potential. Pairwise
edge-disjointness between classes is measured, not assumed or guaranteed.

The factor generator uses sequential rejection sampling. The resulting factors
are edge-disjoint but conditionally sampled; this must not be described as
uniform sampling over all PFJ graphs or as statistically independent factors.

## Suggested paper wording

Describe this as a **packet-level Mininet validation** of the forwarding
policies on a small PFJ topology. Keep claims about hardware throughput,
large-scale control-plane overhead, and failure resilience out of this section.
Report the exact VM/CPU/RAM, Ubuntu, Mininet, OVS, iperf3 and NetworkX versions
from the machine used for the final run, along with the generated CSV results.

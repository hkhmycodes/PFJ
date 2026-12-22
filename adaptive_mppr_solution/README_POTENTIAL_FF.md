# PFJ / LA-SPF-MPPR + Potential-Guided Fast Failover (Mininet)

## Research alignment

This runner is an **additive modification of the current PFJ + LA-SPF-MPPR work**. It preserves:

- the current PFJ generator: connected, edge-disjoint regular spanning planes;
- the current centralized/offline topology knowledge and route computation;
- the existing LA-SPF-MPPR route weights, `epsilon`, four classes, and greedy ingress class selector;
- the existing rule that a flow's selected class remains fixed end-to-end.

It does **not** introduce Per-Plane Link-State, DSN, a distributed control plane, or a new load-balancing algorithm. The only algorithmic change is at the next-hop forwarding state: for each destination and class, a switch can use every tight potential-preserving next hop in an OpenFlow Fast-Failover group.

## Files expected in the same directory

Copy `potential_ff_mininet.py` into the repository's `adaptive_mppr_solution/` directory, alongside:

- `adaptive_mppr.py`
- `mppr_mininet_experiment_la_spf.py`

The new runner imports the existing topology generator, route generators, and LA-SPF selector from those two files. It deliberately does not duplicate or silently fork the current implementation.

## Algorithm implemented

For destination `t` and class `c`, let `H[t,c](v)` be the weighted shortest-path distance already used by LA-SPF-MPPR. The script constructs:

\[
B_{t,c}(v)=\{u\in N(v): H_{t,c}(v)=w_{t,c}(v,u)+H_{t,c}(u)\}.
\]

The current LA-SPF parent is placed first in the bucket order. Other tight successors follow in deterministic order. If there is only one successor, the script installs a direct output action rather than wasting a one-bucket group. If there are two or more, it installs an OpenFlow `type=ff` group with `watch_port` on each bucket.

The class VLAN is not changed at intermediate switches. Thus all hops use the same `(destination, class)` potential. Since every edge weight is positive, every permitted next hop strictly decreases `H`; local failover among those buckets cannot introduce a forwarding loop.

The existing normal-operation ingress selector still applies the existing `stretch_cap` to the **primary** route. The backup route's theoretical hop bound is `1 + epsilon`; with the current default `epsilon=1.5`, that is a loose bound of 2.5. The script records the exact backup stretch for the controlled failure case. Do not claim that every backup is bounded by 1.25 unless the selected parameters and measured results establish it.

## Policies compared in normal operation

- `spf`: one deterministic shortest-path next hop.
- `ovs_select`: native OVS `SELECT` groups over equal-hop shortest next hops.
- `ovs_select_live`: the same `SELECT` groups with `watch_port` on each bucket. This is an OVS live-bucket SELECT variant, **not** an OpenFlow `type=ff` group.
- `ovs_spf_ff`: native OpenFlow `type=ff` groups over equal-hop shortest next hops.
- `mppr4`: the original MPPR-4 with the existing cyclic class assignment.
- `la_spf_mppr`: the current LA-SPF-MPPR with one next hop per switch/class.
- `la_spf_potential_ff`: the same LA-SPF class assignments and primary routes, but with local potential-guided FF groups.

The native OVS `SELECT` group hashes traffic to a bucket; a single flow normally remains on one bucket. `watch_port` can be applied to SELECT buckets in OVS, but that is distinct from the ordered first-live-bucket behavior of a `type=ff` group.

## Workload

By default, the script reuses the existing six-flow hotspot matrix:

```text
9,11
15,0
27,12
8,16
10,2
18,13
```

The current project preflight assigned LA-SPF classes `[0, 0, 1, 0, 1, 0]` to this workload. The script recalculates the assignment with the current selector and writes it to `la_spf_class_assignments.csv`. Supply another `src,dst` CSV with `--pairs-file` if required.

The same traffic pairs are used by all normal-operation policies. Policy order is randomized deterministically per repetition. TCP throughput is measured without concurrent ping traffic. The controlled failure test is a separate phase.

## Run commands

Use the current project environment (the archived experiment manifest recorded Python 3.8.5 and NetworkX 3.1). From `adaptive_mppr_solution/`:

### 1. Offline validation first

```bash
python3 -m pip install networkx==3.1
python3 potential_ff_mininet.py \
  --validate-only \
  --out pff_validate
```

This checks that the newly constructed potential sets reproduce the existing LA-SPF parents, validates strict potential descent, measures how many forwarding states actually have multiple tight successors, and chooses a controlled failure case. It does not start Mininet.

### 2. Mininet smoke test

```bash
sudo mn -c
sudo python3 potential_ff_mininet.py \
  --repeats 1 \
  --duration 5 \
  --failure-repeats 1 \
  --failure-duration 8 \
  --out pff_smoke
```

### 3. Main experiment

```bash
sudo mn -c
sudo python3 potential_ff_mininet.py \
  --repeats 5 \
  --duration 10 \
  --failure-repeats 5 \
  --failure-duration 15 \
  --out pff_main
```

For a different workload:

```bash
sudo python3 potential_ff_mininet.py \
  --pairs-file ../la_spf_run_audit/hotspot_pairs.csv \
  --repeats 5 --duration 10 \
  --failure-repeats 5 --failure-duration 15 \
  --out pff_hotspot
```

Useful options:

- `--route-epsilon` and `--stretch-cap` retain their existing LA-SPF meaning.
- `--skip-mppr4` omits the original MPPR baseline.
- `--skip-select-live` omits the SELECT-with-watch-port variant.
- `--skip-failure-test` omits the controlled failure test.

## Controlled failure test

The script chooses one flow from the same workload for which the selected LA-SPF class has a primary route edge whose switch has at least one additional tight potential successor. It then:

1. installs current LA-SPF-MPPR without FF;
2. starts one TCP flow and continuous timestamped ping probes;
3. disables the selected physical switch-to-switch link after the warm-up period;
4. records total ping loss over the full probe interval (including the warm-up), the first post-failure ping reply, TCP goodput, received bytes, retransmissions, and port state;
5. restores the link;
6. repeats with the same flow, class, and failed link, but installs Potential-FF groups.

The paired failure trials are designed to isolate the local FF mechanism. The route, class, topology, and failed link do not change between the two variants.

The failure model is a directly detected switch-port/link-down event. It does not establish recovery from silent remote failures. BFD or another liveness mechanism would be needed for failures that do not drive the local port down.

## Output files

- `manifest.json`: parameters, software environment, algorithm scope, and selected failure case.
- `topology.json`, `topology_edges.csv`: exact generated topology and plane membership.
- `potential_successor_diagnostics.csv`: group multiplicity, buckets, and local single-link backup coverage by class.
- `la_spf_class_assignments.csv`: selected flow classes and primary routes.
- `throughput_summary.csv`, `throughput_flows.csv`: normal-operation TCP measurements.
- `policy_execution_order.csv`: randomized paired execution order.
- `failure_results.csv`: controlled failure observations for no-FF and Potential-FF.

## Interpretation limits

1. Mininet/OVS results are emulation results, not physical-switch benchmarks.
2. The controller/topology view remains centralized and offline; this experiment does not measure distributed control-plane convergence.
3. `fraction_groups_with_backup` and `single_link_local_backup_coverage` are structural diagnostics. They are not packet-level failover success rates.
4. The controlled failure trial uses one selected failure case per generated topology. The main paper should include a sweep over multiple seeds, flow pairs, and failure locations before making general resilience claims.
5. The backup path remains within the same `(destination, class)` potential. The exact backup stretch must be reported, not assumed to equal the primary route stretch.
6. The script's normal-operation assignment follows the existing selector and therefore may choose class 0 for most flows. Use the recorded class assignments to verify that the modified classes are genuinely exercised.

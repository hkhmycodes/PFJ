# PFJ / LA-SPF-MPPR Potential-Guided Fast Failover: Research Audit

**Audit status:** completed analysis of the archived `pff_main` run. This is an audit of existing outputs, not a new Mininet execution.

## 1. Scope and research alignment

This experiment is an additive evaluation of the current PFJ + centralized/offline LA-SPF-MPPR design. It preserves the existing PFJ factor generator, weighted route construction, four route classes, greedy ingress class selection, and flow-pinned class/VLAN forwarding. The proposed Potential-FF modification installs multiple tight next hops for a fixed destination/class potential and uses OpenFlow Fast-Failover groups for local port-down handling.

It does **not** implement Per-Plane Link-State, DSN, a distributed control plane, or plane-locked end-to-end routing. Plane membership influences route weights, but paths are computed over the union graph. This distinction is important for interpreting the failure case below.

## 2. Run configuration and environment

- Run timestamp (UTC): `2026-12-21T03:50:45Z`
- Runtime: `3.8.5 (default, Jul 28 2020, 12:59:40) 
[GCC 9.3.0]`
- Platform: `Linux-5.4.0-42-generic-x86_64-with-glibc2.29`
- NetworkX: `3.1`
- PFJ: 30 switches, 90 inter-switch links, 6 total degree, 2 spanning factors of degree 3.
- Traffic matrix: six fixed source/destination pairs, repeated across policies; same LA-SPF class assignment in each repetition.
- Normal throughput: 10s per trial, 5 repetitions, link capacity 100.0 Mbit/s, delay 1ms, queue limit 100.
- LA-SPF parameters: `epsilon=1.5`, primary stretch cap `1.25`; four classes; eight randomized BFS reference trees per plane for MPPR family construction.
- Failure test: 5 paired repetitions per variant, link-down duration 15s, warm-up 3.0s, Ping interval 0.05s.

The six traffic pairs and their selected LA-SPF classes were:

| Flow | Source | Destination | Class | Primary route | Hops | Stretch |
|---|---|---|---|---|---|---|
| 0 | 9 | 11 | 0 | 9-26-11 | 2 | 1.000 |
| 1 | 15 | 0 | 0 | 15-13-8-0 | 3 | 1.000 |
| 2 | 27 | 12 | 1 | 27-3-21-12 | 3 | 1.000 |
| 3 | 8 | 16 | 0 | 8-27-20-16 | 3 | 1.000 |
| 4 | 10 | 2 | 1 | 10-27-23-2 | 3 | 1.000 |
| 5 | 18 | 13 | 0 | 18-10-13 | 2 | 1.000 |


Mininet and OVS version strings were not captured in the run manifest. The failure log includes an iperf3 3.7 error response, but the successful throughput phase does not provide an explicit version field.

## 3. Topology checks

The archived graph is a 30-node, 90-edge, 6-regular union of two edge-disjoint spanning 3-regular factors. Re-analysis of the exact `topology_edges.csv` confirms both planes are connected and each has edge-connectivity 3; the union has edge-connectivity 6. These are properties of this generated instance, not evidence of a statistical guarantee over every generated PFJ sample.

| Scope | Nodes | Edges | Degree range | Connected | Edge connectivity |
|---|---|---|---|---|---|
| union | 30 | 90 | 6–6 | True | 6 |
| plane_0 | 30 | 45 | 3–3 | True | 3 |
| plane_1 | 30 | 45 | 3–3 | True | 3 |


## 4. Normal-operation throughput

The table reports aggregate receiver goodput across the six concurrent flows. Each policy has five repetitions on one fixed topology and one fixed traffic matrix. Values are descriptive mean and sample standard deviation; no generalization to other topologies or workloads is justified.

| Policy | n | Mean Mbps | SD | Min | Max |
|---|---|---|---|---|---|
| LA-SPF-MPPR | 5 | 546.93 | 1.90 | 543.98 | 549.29 |
| LA-SPF + Potential-FF | 5 | 545.23 | 3.03 | 541.29 | 548.89 |
| Native OVS SELECT | 5 | 456.27 | 61.95 | 372.10 | 546.98 |
| OVS SELECT + watch_port | 5 | 457.06 | 58.97 | 368.98 | 535.15 |
| Original MPPR-4 | 5 | 464.62 | 82.41 | 350.15 | 545.57 |
| SPF | 5 | 355.16 | 6.69 | 344.03 | 362.04 |
| SPF + Fast Failover | 5 | 353.19 | 10.96 | 340.50 | 364.77 |


The LA-SPF-MPPR mean was **546.93 Mbit/s** (SD 1.90); LA-SPF + Potential-FF was **545.23 Mbit/s** (SD 3.03). The paired per-repetition mean difference (Potential-FF minus LA-SPF) was **-1.69 Mbit/s (-0.31%)**. This small descriptive decrease indicates that the FF installation did not materially reduce aggregate goodput in this particular normal-operation test. It is not a statistical non-inferiority result.

The OVS SELECT variants exhibited much larger run-to-run variability in this workload. That observation should be reported as a result of this particular fixed traffic matrix and OVS/Mininet setup, not as evidence that LA-SPF generally outperforms ECMP.

Per-flow receiver-goodput observations (30 flow observations per policy: six flows across five repetitions) are summarized below. These repeated observations are clustered by the same six source/destination pairs and should not be treated as 30 independent topologies or independent traffic matrices.

| Policy | n flow obs. | Mean Mbps | SD | Median | Min | Max |
|---|---|---|---|---|---|---|
| LA-SPF-MPPR | 30 | 91.15 | 0.92 | 91.42 | 89.19 | 92.31 |
| LA-SPF + Potential-FF | 30 | 90.87 | 1.10 | 91.36 | 88.56 | 91.98 |
| Native OVS SELECT | 30 | 76.05 | 25.47 | 90.27 | 11.21 | 92.45 |
| OVS SELECT + watch_port | 30 | 76.18 | 25.00 | 89.85 | 8.82 | 92.25 |
| Original MPPR-4 | 30 | 77.44 | 24.97 | 89.36 | 14.78 | 92.31 |
| SPF | 30 | 59.19 | 28.33 | 67.16 | 8.66 | 91.64 |
| SPF + Fast Failover | 30 | 58.86 | 28.04 | 63.72 | 7.61 | 92.46 |


## 5. Potential-successor coverage and route stretch

| Class | States with backup | Route-edge coverage | Mean stretch | P95 stretch | Max stretch |
|---|---|---|---|---|---|
| 0 | 48.2% | 28.9% | 1.000 | 1.000 | 1.000 |
| 1 | 20.6% | 11.1% | 1.091 | 1.500 | 1.667 |
| 2 | 24.5% | 13.4% | 1.044 | 1.333 | 1.500 |
| 3 | 34.5% | 20.3% | 1.009 | 1.000 | 1.333 |


The structural diagnostics are computed over 870 forwarding states per class (30 destinations × 29 non-destination switches). For Class 1, only 20.6% of forwarding states had more than one tight successor, and 11.1% of tested primary-route-edge cases had a local potential-preserving backup. These percentages have different denominators and must not be conflated. Backup stretch is reported only for cases where such a local backup exists.

The current Potential-FF algorithm preserves the same weighted potential `H[t,c]` at every hop. With strictly positive link weights, every selected next hop decreases that potential, so local switching among installed tight successors is loop-free for a fixed destination/class forwarding state. This is a property of the forwarding construction; it does not imply that a backup exists for every failed route edge.

## 6. OpenFlow state cost

The LA-SPF and LA-SPF + Potential-FF policies each installed 3,642 flow entries. Potential-FF additionally installed 1,111 group entries and 2,903 group buckets on this topology. By comparison, the OVS SELECT/SELECT-live and SPF-FF baselines installed 419 group entries and 1,301 buckets. Thus the current Potential-FF implementation has a substantial group-state footprint. This count is an implementation-level table/group count and does not by itself establish hardware resource feasibility.

## 7. Controlled failure trial: what the data supports

The paired failure experiment used flow `27→12`, Class 1, with link `27–3` disabled at switch 27. OVS reported the selected port down in all 10 trials. The no-FF trials recorded zero bytes on the nominated backup egress port. The Potential-FF trials recorded 294–490 transmitted bytes on that port (positive in all five trials). This is evidence that the FF group caused egress activity on the nominated backup port.

It is **not** evidence of successful end-to-end recovery:

- no failure-trial row contains valid receiver Goodput, receiver bytes, or sender retransmission measurements;
- no paired recovery-latency estimate is available (1 latency field(s) populated across ten rows, not paired). The single populated 4.312 ms field belongs to a no-FF trial; the script timestamps the event immediately before issuing `ifconfig down`, so this first post-timestamp reply may have been in flight before the link-down took effect and is not a defensible recovery measurement;
- the no-FF iperf3 clients were killed with exit code `-9`, while Potential-FF trials returned `server is busy running a test` (exit code 1);
- Ping observation counts differ sharply: no-FF 362–363 probes, Potential-FF 69–72. The script waits for iperf3 to finish before stopping and parsing Ping, so the iperf outcomes produce unequal Ping observation windows. Therefore whole-trial Ping-loss percentages are not comparable between variants.

The existing failure-trial results must consequently be treated as **instrumentation-limited exploratory evidence**. Do not use the Ping-loss percentages or iperf fields as evidence of superior recovery.

## 8. Plane-membership audit of the selected failure case

A critical clarification: the primary route is not plane-confined. Its first two edges are in Plane 1 and its last edge is in Plane 0. The predicted local Potential-FF route uses Plane 1 for all three hops. Thus the current algorithm uses plane-aware weights but computes on the union graph; it does not enforce a single plane per path, nor does it select a complete backup route from the other plane.

| Route | Hop | Edge | Plane |
|---|---|---|---|
| primary | 1 | 27–3 | 1 |
| primary | 2 | 3–21 | 1 |
| primary | 3 | 21–12 | 0 |
| predicted_union_potential_backup | 1 | 27–25 | 1 |
| predicted_union_potential_backup | 2 | 25–22 | 1 |
| predicted_union_potential_backup | 3 | 22–12 | 1 |


This is consistent with the script's formulation: the FF buckets are tight successors under the same union-graph weighted potential `H[t,c]`, and the class VLAN is unchanged end-to-end. The current run therefore evaluates **union-potential local failover**, not plane-aware cross-plane failover.

## 9. Audit conclusions

1. **Normal operation:** Potential-FF retained near-identical aggregate goodput to LA-SPF-MPPR in this one five-repeat workload (−0.31% descriptive mean difference).
2. **Structural availability:** local tight successors exist for only a subset of route-edge cases; coverage varies materially by class and is lowest for Class 1 in this topology.
3. **Forwarding-state cost:** the current Potential-FF policy adds 1,111 groups and 2,903 buckets relative to LA-SPF-MPPR.
4. **Failure handling:** OVS link-down detection was observed in all trials, and positive backup-port egress bytes occurred in all five Potential-FF trials. End-to-end recovery, TCP goodput, retransmission behavior, and recovery latency were not validly measured.
5. **PFJ plane utilization:** the selected fallback remained in Plane 1, while the primary route mixed both planes. This experiment does not yet demonstrate cross-plane failover or plane-disjoint protection.

## 10. Required fixes before the next failure experiment

- Run a **Ping-only** paired failure experiment first; do not couple the Ping observation window to iperf process completion.
- Restart or isolate iperf3 server sessions between each paired trial (and preferably allocate a fresh port/session per trial); verify server availability before starting the client.
- Record timestamps for link-down, first failed probe, first restored probe, and sustained restoration (e.g. several consecutive replies), rather than deriving recovery from only the first post-event reply.
- Measure both forward and reverse directions. A one-way FF path is insufficient for TCP/round-trip connectivity.
- Preserve a per-trial packet counter/port counter snapshot before and after failure, and record the actual FF bucket selected.
- For the PFJ-specific extension, compare union-potential local FF with a separate plane-aware backup policy; ensure the backup route remains in a different plane and verify complete path edge-disjointness. Do not change the current LA-SPF base selector while making this comparison.
- Re-run across multiple topology seeds and multiple failure cases before making general resilience claims.

## 11. Files and reproduction

Raw outputs are preserved under `data/raw/pff_main/`; the original submitted RAR is preserved under `data/source/`. `scripts/analyze_pff_main.py` regenerates the tables and figures without rerunning Mininet. The runner snapshot is included under `data/source/potential_ff_mininet.py`; the run manifest does not record the runtime SHA-256 of that script, so exact runtime-code identity is not independently established by the archived manifest.

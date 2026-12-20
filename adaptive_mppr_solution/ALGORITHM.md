# LA-SPF-MPPR algorithm and rationale

## 1. Problem addressed

The original MPPR implementation builds four plane-potential arborescences per destination but assigns a class cyclically by flow index. Its path-class choice is independent of the active paths selected for other destinations. This can force detours and create same-direction link contention among concurrent flows with different destinations.

A path-diversity statistic measured among alternative paths for one source-destination pair does not characterize contention among simultaneously active paths for different pairs. The revised algorithm makes route selection a flow-level decision.

## 2. Route-set construction

For every destination `t`, construct four rooted arborescences.

### Class 0: shortest-path primary

Compute unweighted distances `d_t(v)` in the union graph. For every `v != t`, select one neighbor `u` satisfying:

`d_t(u) = d_t(v) - 1`.

The deterministic tie-break makes this a destination-rooted shortest-path arborescence. Every primary route has stretch exactly one.

### Classes 1--3: weighted plane-aware alternatives

Maintain an undirected edge reuse counter `R_t(e)` across previously constructed classes for destination `t`. For alternative class `c`, prefer plane `p = c mod K` and assign:

`w_{t,c}(e) = 1 + epsilon` if `R_t(e) > 0` or `e` is outside the preferred plane; otherwise `w_{t,c}(e) = 1`.

Run Dijkstra from destination `t` under these strictly positive edge weights. Install the parent of each node on its weighted shortest path as its next hop. Update the reuse counter after constructing the tree.

The exact implementation is in `adaptive_mppr.py`.

## 3. Loop-freedom argument

For class 0, every forwarding hop strictly decreases the integer potential `d_t(v)`. Therefore a cycle is impossible and every route reaches `t`.

For class `c > 0`, let `H_{t,c}(v)` be the weighted shortest distance from `v` to `t`. Every selected parent `u` satisfies:

`H_{t,c}(v) = w_{t,c}(v,u) + H_{t,c}(u)`.

Because every edge weight is strictly positive, `H_{t,c}(u) < H_{t,c}(v)`. The potential decreases strictly at every hop, so a forwarding cycle is impossible. The class is kept fixed along the path; the algorithm does not switch independently between class potentials at intermediate switches.

## 4. Path-stretch property

All weighted edge weights lie in `[1, 1+epsilon]`. Let `P_c` be the route selected by weighted Dijkstra and `P_0` an unweighted shortest-hop path. Then:

`|P_c| <= w(P_c) <= w(P_0) <= (1+epsilon) d_G(s,t)`.

This is a formal, but loose, construction bound. More importantly, the ingress selector applies a per-flow hard filter:

`|P_c(s,t)| / d_G(s,t) <= tau`,

where `tau=1.25` in normal operation. Class 0 guarantees that at least one eligible path exists whenever the original graph is connected and no failed link invalidates that primary path.

## 5. Load-aware class selection

At flow setup, the controller has candidate paths for the new flow and an estimate of active/reserved traffic on directed links. For each eligible class, it predicts the link utilization after adding the flow and compares candidates lexicographically by:

1. projected maximum directed-link utilization;
2. sum of squared projected directed-link utilizations;
3. path stretch;
4. hop count;
5. deterministic class index.

Flows with fewer eligible candidate classes are processed first; higher-demand flows are prioritized among equally constrained flows. The assigned class is pinned at ingress for the lifetime of the flow. When a flow terminates, its reservation is released.

This greedy selector is a heuristic, not a global optimum. For small demand sets, exhaustive assignment can be retained as an offline upper bound. The production selector does not enumerate all `C^F` assignments.

## 6. Preliminary graph-level screening

On the archived 30-node, 90-edge PFJ topology, 500 six-flow node-disjoint traffic matrices were generated. Each flow was assigned an estimated demand of 90 Mbit/s and each directed link a capacity of 100 Mbit/s. Results:

| Policy | Workloads with at least one over-capacity directed link | Mean maximum directed-link utilization | Mean total hops | Mean stretch |
|---|---:|---:|---:|---:|
| Shortest path | 15.2% | 1.0368 | 12.11 | 1.000 |
| ECMP-4, cyclic | 17.0% | 1.0548 | 12.11 | 1.000 |
| Original MPPR-4, cyclic | 32.0% | 1.1880 | 15.586 | 1.338 |
| LA-SPF-MPPR, greedy, `tau=1.25` | 7.0% | 0.9630 | 12.11 | 1.000 |

The selected algorithm reduced the share of workload matrices with a projected over-capacity directed link from 15.2% (shortest path) to 7.0%, while keeping mean route length equal to shortest path. This is a deterministic route-load screen on one fixed topology, not a TCP throughput result or a multi-topology statistical study.

On the three archived traffic matrices, the selector assigned all 18 flows to class 0; their reconstructed shortest paths had no over-capacity directed link at the configured 90/100 Mbit/s demand/capacity ratio. The original Mininet script did not log actual installed paths, so the reconstruction depends on deterministic route generation and should be confirmed in the user's NetworkX 3.1 VM. The revised runner logs the exact installed path.

## 7. Backup-path screening

With `epsilon=1.5` and the four preinstalled classes, among 1,764 primary-path-edge failure cases:

- 71.8% had at least one precomputed alternative avoiding the failed primary-path edge;
- 57.7% had such an alternative with stretch at most 1.25;
- 60.0% of source-destination pairs had an alternative route fully edge-disjoint from the primary route.

These are structural route-table metrics only. They do not measure failure detection, restoration time, or traffic continuity. A failure-mode controller may use a larger stretch cap (e.g. 1.5) when no normal-operation path survives, or recompute routes if no preinstalled class is feasible.

## 8. Chosen design and its limitations

LA-SPF-MPPR is the best fit for the current problem because it removes the unconditional detour penalty while retaining route diversity as an option. It is preferable to:

- **Original plane-potential MPPR with cyclic selection:** too many flows are forced onto detours without evidence that those paths relieve active congestion.
- **Pure shortest path:** preserves hop efficiency but has less ability to choose among equal-cost alternatives using active-flow load.
- **Pure ECMP-style cyclic selection:** chooses shortest paths but does not coordinate different flows' choices.

The method requires a controller or ingress policy capable of maintaining directed-link reservations/telemetry and selecting a route class at flow setup. Its current evaluation is for homogeneous demands. Heterogeneous demands require per-flow rate estimates. The class trees are not guaranteed to be globally edge-disjoint. The next required evidence is packet-level Mininet validation with randomized policy order, identical traffic pairs per repetition, explicit queues, no concurrent ping during throughput, and recorded per-flow paths/retransmissions.

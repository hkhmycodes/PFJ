# Algorithm Improvement Investigation: Speed, Scalability and Diversity

## 1. Scope

This note evaluates the implementation-level improvements added after Experiment 2B. The objective is not to claim a universal improvement over Link-State; it is to identify a forwarding design that balances route stretch, path diversity, state size and execution cost.

The investigated changes are:

1. Compile strictly descending successor lists once per destination and potential.
2. Separate route generation time from correctness-validation time.
3. Precompute destination-rooted potential arborescences, so each packet class uses a fixed next-hop tree.
4. Increase the number `C` of route classes beyond the number `K` of topology planes.
5. Compare soft edge-reuse penalties with strict unused-edge preference.

## 2. Mathematical safety

For each route class `c`, fix a plane-specific potential `Phi_c(v,t)`. Every non-target vertex has at least one neighbor in the physical union with a strictly smaller `Phi_c`, because a spanning reference tree in that plane contains a first hop toward the destination.

Choose exactly one such neighbor per vertex. The resulting next-hop function strictly decreases a non-negative integer potential. Therefore it has no directed cycle, and every node reaches the unique sink, the destination. Each class yields a valid destination-rooted in-arborescence.

This theorem establishes loop freedom and delivery per route class. It does not establish edge-disjointness between classes.

## 3. Pilot configuration

The N=500 pilot used:

- PFJ: `d=6`, `K=2`, `q=3`.
- `m=8` reference trees per plane.
- `C in {2,4,8}` route classes.
- 20 sampled sources and 100 sampled destinations.
- 8 route IDs per source-destination pair.
- One independently generated PFJ graph trial.
- Soft edge-reuse penalty `lambda=6`.
- Python 3.13.5, NetworkX 3.6.1, NumPy 2.3.5.

This is a software pilot on one graph, not a publication-quality statistical experiment. It does not measure packet-level throughput, hardware forwarding latency or congestion control.

## 4. N=500 route-quality pilot

| Policy | Mean hops | Mean stretch | Mean edge Jaccard | Edge-disjoint route-pair fraction | Distinct-path fraction |
|---|---:|---:|---:|---:|---:|
| Union-Steepest | 4.723 | 1.265 | 0.821 | 0.092 | 0.194 |
| Union-FlowHash | 5.510 | 1.495 | 0.444 | 0.370 | 0.453 |
| Union-Edge-Repulsion | 5.318 | 1.442 | 0.388 | 0.421 | 0.524 |
| Plane-Indexed Repulsion | 6.152 | 1.704 | 0.155 | 0.699 | 0.716 |
| Potential Arborescence C=2 | 5.644 | 1.536 | 0.445 | 0.512 | 0.248 |
| Potential Arborescence C=4 | 6.118 | 1.678 | 0.264 | 0.631 | 0.416 |
| Potential Arborescence C=8 | 6.358 | 1.756 | 0.192 | 0.668 | 0.633 |

The arborescence rows use eight route IDs per pair. Therefore C=2 and C=4 necessarily reuse some route classes, while C=8 can assign one route class per flow ID. Increasing C improves the observed diversity but increases stretch and FIB state. For C=8, the pilot's edge-disjoint route-pair fraction (0.668) is close to the dynamic plane-indexed repulsion baseline (0.699), while mean stretch is slightly higher (1.756 vs. 1.704).

The `strict_avoid_used_c2` variant produced mean stretch 1.540, edge Jaccard 0.444 and edge-disjoint fraction 0.513, essentially similar to soft C=2. Its build time was higher. The present pilot does not justify retaining the strict variant as the default.

## 5. Arborescence overlap diagnostic

The builder records how many undirected edges each new arborescence reuses from earlier classes. At N=500, for the eight soft-penalty classes, the mean reused-edge counts by class were:

`0, 91.2, 240.2, 329.5, 414.1, 457.8, 486.0, 494.6` (each tree has 499 selected edges).

Thus later arborescences increasingly reuse global edges, even though many source-destination route pairs remain edge-disjoint. This is why route-pair diversity must be measured separately from edge-disjointness of the complete arborescence edge sets.

For strict C=2, the second tree encountered an average of about 89.3 vertices with no unused descending edge. Consequently, strict local avoidance did not produce globally edge-disjoint arborescences. Its fallback counter makes this limitation explicit.

## 6. Execution-time pilot

For the same N=500, m=8, C=2/4/8, 20-source, 100-destination pilot:

| Component | Time (seconds) |
|---|---:|
| Potential snapshots (all 100 destinations) | 0.400 |
| Successor-index compilation | 0.469 |
| Soft arborescence construction (C=8, all destinations) | 3.671 |
| Strict arborescence construction (C=2, all destinations) | 0.970 |
| C=8 arborescence route walks | 0.029 |
| Plane-indexed repulsion route generation | 0.669 |
| Union FlowHash route generation | 0.388 |
| Union edge-repulsion route generation | 0.536 |

Route-generation timers exclude validation checks. The C=8 arborescence route-walk phase was about 23 times faster than plane-indexed per-pair repulsion in this pilot. However, this comparison excludes the 3.671 seconds needed to build the C=8 arborescences. The arborescence method shifts computation from per-source/per-flow route generation into destination-level FIB construction. It is attractive when many flows reuse the same destination and route classes; it is not necessarily cheaper when only a small number of flows are active.

The entire run, including graph generation, potentials, indexes, arborescence construction, all routing variants, validation, and CSV output, completed in 13.33 seconds for the N=500, m=8, one-trial configuration on the recorded software environment.

A separate kernel benchmark before this change measured a compiled successor-list route selector at approximately 1.93x the speed of the legacy route function for the same N=500 workload. This microbenchmark is software-only and should not be interpreted as a hardware forwarding result.

## 7. Scalability implications

For `R` destination prefixes, `K` planes, `m` trees per plane and `C` route classes:

- Potential generation per destination: `O(K*m*N)`.
- Arborescence construction per destination: `O(C*E)`.
- Installed FIB entries per switch: `O(C*R)`.
- Data-plane decision: one next-hop lookup per hop, `O(1)` local decision work.

For bounded-degree PFJ (`E=Theta(N)`), potential and arborescence construction over all destinations is `O(R*N*(K*m + C*d))`. If `R=Theta(N)`, total controller-side construction is quadratic in `N` for fixed K, m, C and d.

This does not yet prove a lower asymptotic control-plane cost than Link-State. Link-State stores `O(E)` topology state per router and `O(R)` FIB entries; the arborescence approach stores `O(C*R)` next-hop entries per router, plus reference-tree/label state and the cost of distributing/installing the FIB. A fair control-plane comparison must include all of those costs.

The strongest current claim is narrower: the arborescence representation offers fast, proactive per-hop forwarding decisions and provides multiple loop-free route classes, with an empirically promising diversity/stretch trade-off in the N=500 pilot.

## 8. Recommendation

1. Keep `Union-Steepest`, `Union-FlowHash`, and `Union-Edge-Repulsion` as comparison baselines.
2. Treat **multi-class potential arborescence forwarding** as the main candidate for the next stage.
3. Use C=4 and C=8 as the primary trade-off points; C=2 offers shorter routes but fewer distinct choices when more than two flow classes are required.
4. Do not claim edge-disjointness as a deterministic property. Report route-pair edge-disjoint fraction and arborescence edge reuse separately.
5. Run at least 20 independent PFJ graph trials at N=100, 200 and 500 before incorporating these pilot values as final paper results.
6. After selecting C and m, implement the FIB format and test it in Mininet. Mininet is needed to assess TCP/UDP behaviour, latency, packet loss, route-class stability and link-failure recovery; the current code does not measure these.

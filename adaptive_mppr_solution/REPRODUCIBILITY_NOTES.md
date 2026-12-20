# Reproducibility and interpretation notes

## Selected candidate

The proposed candidate for the next Mininet experiment is **Load-Aware Shortest-Path-First MPPR (LA-SPF-MPPR)**. It is not yet a validated throughput improvement.

## What was executed here

1. Python bytecode compilation for the algorithm, screen, archived-workload tool, builder, and revised Mininet runner.
2. A full route-table validation on the archived 30-switch, 90-edge topology: all four policies generated; every destination/class route was checked for reachability and cycle freedom; the primary route was checked against unweighted shortest-path length.
3. A 500-workload route-load screening experiment with six node-disjoint source-destination pairs per workload, 90 Mbit/s estimated demand per flow, and 100 Mbit/s per directed link.
4. Re-assignment of the three archived traffic matrices to the new route sets.

The screen ran under NetworkX 3.6.1 in the analysis environment. The original Mininet VM manifest records NetworkX 3.1. The archived topology was regenerated and its edge set matched exactly, but Dijkstra/BFS tie-breaking can be version-sensitive. Re-run the supplied scripts in the original NetworkX 3.1 environment before treating every individual path choice as byte-for-byte reproducible.

## Interpretation limits

- The 500 traffic matrices are randomized workloads on one fixed topology, not 500 independent topologies.
- The load model uses estimated/reserved flow demand; the experiment does not enforce a 90 Mbit/s per-flow cap.
- The route selector is greedy, not an optimal multi-commodity-flow solver.
- Backup coverage is a graph-level precomputation result, not failure detection or failover-time measurement.
- The revised Mininet/OVS packet experiment has passed source compilation and `--validate-only`; actual packet-level execution must be performed in the user's Mininet VM.
- Do not replace the existing measured MPPR throughput with an inferred LA-SPF-MPPR throughput. The new policy must be measured.

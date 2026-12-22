# Research decision log — Potential-FF audit

## Retain

- PFJ topology snapshot and the exact raw Mininet outputs.
- The normal-operation comparison between existing LA-SPF-MPPR and LA-SPF + Potential-FF.
- The class-specific structural availability analysis.
- The OpenFlow group-state counts.
- The observed backup-port TX activity, described conservatively.

## Do not claim from this run

- End-to-end connectivity restoration or successful TCP recovery after failure.
- A measured fast-failover latency.
- A valid comparison of whole-trial Ping loss in the paired failure trials.
- A recovery advantage over Native OVS SELECT or SPF-FF.
- A cross-plane failover property or plane-disjoint backup path.
- General performance across PFJ topology instances or traffic matrices.

## Next experiment must be designed to resolve

1. Ping-only paired failure trials with an explicit event timeline and stable probing duration.
2. Server lifecycle isolation for iperf3 before measuring TCP under failure.
3. Forward and reverse forwarding-state installation and verification.
4. Actual backup path tracing, not only the first backup egress byte counter.
5. A separate Plane-Aware Potential-FF variant compared to the current union-potential version, preserving the existing LA-SPF base selector.

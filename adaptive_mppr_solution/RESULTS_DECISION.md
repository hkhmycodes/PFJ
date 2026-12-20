# Decision: adopt LA-SPF-MPPR for the next packet-level experiment

## Decision

Replace the current **cyclic class selection** in the proposed MPPR data plane with **Load-Aware Shortest-Path-First MPPR (LA-SPF-MPPR)**. Keep the original plane-potential implementation as a comparator, not the default route-selection policy.

## Rationale

- The original implementation uses cyclic class assignment unrelated to link load and can select longer paths even where no detour is necessary.
- Class 0 in the new algorithm is guaranteed shortest. Three weighted, plane-aware loop-free arborescences remain available as alternatives.
- The ingress/controller selects a class based on predicted directed-link utilization while enforcing a hard stretch cap.
- The class is fixed for the entire flow, preserving the loop-freedom argument and avoiding per-packet path changes.

## Why epsilon=1.5 and stretch cap=1.25

The route-construction parameter `epsilon=1.5` produced a useful reserve of backup paths without the more aggressive stretch distribution of larger penalties. The hard selected-route cap `1.25` protects normal traffic from long detours. The cap can be relaxed to 1.5 in a failure mode, subject to policy approval.

These are screening parameters, not globally optimized constants. They should be retained for the first Mininet ablation to avoid adding a tuning matrix prematurely.

## Evidence status

- Algorithm source and graph-level validation: completed.
- 500 randomized six-flow screens on the one archived topology: completed.
- Archived three traffic matrices re-assigned at route level: completed; all choose class 0 and avoid projected directed-link overload.
- Mininet packet-level validation of LA-SPF-MPPR: **not yet run**.

The original Mininet throughput figures remain the only packet-level measurements. No throughput improvement should be claimed until the revised experiment runs successfully.

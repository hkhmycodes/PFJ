# Data dictionary

## Archived run outputs (`data/raw/pff_main/`)

- `manifest.json`: run timestamp, software/platform details, parameters, topology summary, selected failure case, diagnostics, and methodology notes.
- `topology.json`: node list, union edge list, node degrees, and plane edge sets.
- `topology_edges.csv`: one row per physical link, labelled by plane (`plane,u,v`).
- `throughput_summary.csv`: one row per policy/repetition, with aggregate receiver goodput, mean per-flow goodput, directional utilization, timing, and installed Flow/Group/Bucket counts.
- `throughput_flows.csv`: one row per flow/policy/repetition, with receiver goodput, received bytes, retransmissions, class and primary path information where available.
- `la_spf_class_assignments.csv`: six hot-spot pairs, assigned LA-SPF class, primary route, hop count, stretch, and greedy selector's projected load objective.
- `potential_successor_diagnostics.csv`: class-specific counts of forwarding states, multi-bucket states, successor counts, route-edge backup coverage, and backup stretch statistics.
- `policy_execution_order.csv`: randomized execution order and exact traffic pairs for each normal-operation repetition.
- `failure_results.csv`: ten rows for the five paired no-FF/Potential-FF failure repetitions, including OVS link state, backup-port byte deltas, Ping data, iperf result/error, and installed rule/group counts.

## Important measurement fields

- `aggregate_receiver_goodput_mbps`: sum of receiver goodput for the six concurrent TCP flows in one normal-operation policy/repetition.
- `receiver_goodput_mbps`: per-flow receiver goodput; empty in the failure test when iperf3 did not produce a valid receiver summary.
- `fraction_groups_with_backup`: number of forwarding states with more than one tight successor divided by all forwarding states for that route class.
- `single_link_local_backup_coverage`: fraction of tested primary-route-edge cases for which a local tight successor avoids the failed edge. This is not end-to-end route survivability.
- `backup_port_tx_bytes`: TX-byte delta on the nominated backup egress port at the switch where the selected primary next-hop link failed. It indicates port activity only.
- `ping_loss_pct_total_trial`: whole-trial loss, including pre-failure warm-up. The values are not comparable across variants here because their Ping observation windows differed.
- `failure_recovery_latency_s`: one value was populated, but it is not a valid recovery estimate for the reasons in `notes/SOURCE_AND_MEASUREMENT_AUDIT.md`.

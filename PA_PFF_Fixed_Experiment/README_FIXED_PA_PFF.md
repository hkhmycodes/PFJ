# PA-PFF failure-probe fix (Mininet / OVS)

This is a drop-in replacement for `plane_aware_spf_pff_mininet.py`.

## Root cause fixed

The previous failure runner computed a floating-point value for the ping deadline and passed it to `ping -w`, e.g. `-w 14.0`. The Mininet VM is Ubuntu 20.04 and ships the older `iputils-ping` 20190709 family, whose `-w` parser expects an integer deadline. The ping process therefore exited before sending probes. The old code then killed/waited for it without preserving the command output, which produced empty ping statistics and zero failover egress counters for every policy, including plain SPF.

The replacement:

- passes an integer `-w` deadline;
- forces `LC_ALL=C` and `LANG=C` for the fractional `-i` interval;
- checks that ping is still alive after launch and reports its exact command/output if it exits early;
- waits for the deadline to expire normally so the ping summary is emitted;
- records ping exit status, command, output tail, pre-failure replies, replies during failure and post-restore replies;
- records OVS `dump-group-stats` and `dump-groups` output at the two failure switches;
- calculates per-bucket packet/byte deltas for the PA-PFF forward and reverse FF groups;
- always restores the failed Mininet link in a `finally` block;
- writes each failure row to CSV immediately, preserving earlier rows if a later policy fails.

The FF group layout itself remains the same: primary bucket first, backup bucket second; both use `watch_port`. The backup bucket changes to a per-failure backup VLAN label and forwards onto the precomputed residual-union or alternate-plane SPF suffix. The new group counters let us test whether this actual transition occurs.

## Install

Copy this file over the existing runner in `~/adaptive_mppr_solution/`:

```bash
cp plane_aware_spf_pff_mininet.py ~/adaptive_mppr_solution/plane_aware_spf_pff_mininet.py
cd ~/adaptive_mppr_solution
python3 -m py_compile plane_aware_spf_pff_mininet.py
```

Keep the existing project modules and frozen topology beside it:

- `plane_aware_spf.py`
- `adaptive_mppr.py`
- `potential_ff_mininet.py`
- `mppr_mininet_experiment_la_spf.py`
- `input/topology.json`

## First fixed smoke test

Run a single repetition first. This still runs the ten normal-operation policies, followed by the six controlled-failure policies, but uses only one failure repetition:

```bash
sudo mn -c
sudo python3 plane_aware_spf_pff_mininet.py \
  --topology-json input/topology.json \
  --repeats 1 \
  --duration 5 \
  --stretch-cap 1.25 \
  --failure-test \
  --failure-repeats 1 \
  --failure-warmup 2 \
  --failure-hold 3 \
  --failure-post 2 \
  --ping-interval 0.05 \
  --out pa_pff_fixed_smoke
```

## Expected diagnostic columns

For every failure row:

- `ping_parse_valid` should be `True`;
- `ping_sent` should be a positive integer;
- `pre_failure_replies` should be positive if the installed route works before the failure;
- `link_down_seen_by_ovs` and `reverse_link_down_seen_by_ovs` should be `True`.

For `plane_aware_spf_pff` and `plane_aware_spf_pff_plane` specifically:

- `forward_ff_backup_bucket_packet_delta` and `reverse_ff_backup_bucket_packet_delta` should be positive if both FF groups actually select their backup bucket;
- `backup_port_tx_bytes_during_failure` and `reverse_backup_port_tx_bytes_during_failure` should be positive;
- `replies_during_failure` should be positive for successful bidirectional ICMP continuity;
- `pa_pff_failure_test_passed` is `True` only when both directions show FF backup-bucket use, backup-port egress, detected link-down, and at least one ICMP reply during the outage.

For plain `spf` and `plane_aware_spf` without FF, replies during the outage are not expected for the selected unique-next-hop failure case. `ovs_spf_ff` and `ovs_select_live` are controls; they may or may not have a usable alternative for that particular failed hop.

If `ping_parse_valid=False`, inspect `ping_command`, `ping_exit_code`, and `ping_output_tail`. If the group stats show a positive group packet delta but a zero backup-bucket delta, inspect `forward_group_stats_during` and `forward_ff_group_description_during` (and their reverse equivalents). These fields distinguish a probe problem, a group-liveness problem, and a downstream backup-label/forwarding problem.

## Full experiment

Only after the smoke test gives valid ping statistics and the group/bucket counters show the expected behavior, run:

```bash
sudo mn -c
sudo python3 plane_aware_spf_pff_mininet.py \
  --topology-json input/topology.json \
  --repeats 5 \
  --duration 10 \
  --stretch-cap 1.25 \
  --failure-test \
  --failure-repeats 5 \
  --failure-warmup 2 \
  --failure-hold 5 \
  --failure-post 2 \
  --ping-interval 0.05 \
  --out pa_spf_pff_main_fixed
```

Do not replace the older `pa_spf_pff_main` directory. Keep this as a new independent run for provenance.

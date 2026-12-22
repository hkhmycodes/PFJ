# Source and measurement audit notes

## Runner/source scope

The included `data/source/potential_ff_mininet.py` is the runner snapshot reviewed alongside the archived `pff_main` outputs. The run's `manifest.json` records the environment and experiment parameters, but not a SHA-256 digest of the exact script on the Mininet VM. The snapshot is therefore supplied for traceability, while exact binary/script identity at runtime remains unverified.

The base project code was read from the public `hkhmycodes/PFJ` repository at commit `3c1f928519c17f56cfec8bbf4d2885a7999e7945`, specifically `adaptive_mppr_solution/adaptive_mppr.py` and `adaptive_mppr_solution/mppr_mininet_experiment_la_spf.py`.

## Relevant control flow in the Potential-FF runner

The failure runner starts timestamped Ping and iperf3, sleeps for the warm-up, records `failure_epoch`, issues the two `ifconfig down` operations, then waits for iperf3 to complete before it signals Ping with SIGINT and parses its output. This causes the final Ping observation duration to depend on the iperf3 process outcome.

The timestamp used as the failure epoch is assigned immediately before the interface-down commands. Consequently, the first Echo Reply timestamp after `failure_epoch` may correspond to a packet that was already in flight before the link was actually down. The one recorded 4.312 ms interval in the no-FF repetition must not be interpreted as recovery latency.

## Failure data completeness

- 10/10 trials: OVS port state reported `LINK_DOWN`.
- 5/5 Potential-FF trials: nominated backup egress port TX-byte delta > 0; 0/5 no-FF trials.
- 0/10 trials: valid receiver Goodput, receiver bytes, or sender retransmission values.
- 0/5 Potential-FF trials: iperf3 completed with a valid receiver result; all returned a `server is busy running a test` error.
- 0/5 no-FF trials: iperf3 completed; all clients were killed after timeout (`-9`).
- Ping transmitted counts were unequal between variants, so whole-trial Ping loss rates are not a matched comparison.

## What the backup-port counter proves (and does not prove)

The TX-byte delta is read from the port corresponding to the nominated alternative next hop at the failed switch. A positive delta confirms egress-port activity during the failure interval. It does not independently prove that packets reached the destination, that the reverse path worked, or that a TCP flow recovered. Further packet-level evidence and reverse-direction testing are required.

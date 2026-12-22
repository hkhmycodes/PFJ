| Check | Observed | Interpretation |
|---|---|---|
| OVS Link Down observed | 10/10 | Usable as confirmation that the interface state changed. |
| Backup-port TX bytes | 5/5 Potential-FF trials > 0; 0/5 no-FF | Evidence of egress activity on nominated backup port; not proof of end-to-end delivery. |
| iperf3 completion | 0/10 successful valid receiver measurements | No usable failure-period TCP goodput or retransmission comparison. |
| Ping sample counts | no-FF 362–363; Potential-FF 69–72 | Observation windows differ; whole-trial loss percentages are not comparable. |
| Recovery latency | 1 record(s) present, not paired | No valid paired recovery-latency estimate. |
| Failure-test interpretation | Exploratory / instrumentation-limited | Do not present ping loss or iperf failure data as evidence of recovery superiority. |

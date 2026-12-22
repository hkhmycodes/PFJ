# Research Audit Addendum: PFJ / LA-SPF-MPPR Potential-FF

**Target repository location:** `la_spf_run_audit/potential_ff_main/`

This folder documents the archived `pff_main` Mininet/OVS run completed on 2026-12-21 UTC. It is an additive audit of the existing PFJ + centralized/offline LA-SPF-MPPR paper direction. It does not replace the existing `la_spf_run_audit` stress-test material.

## Main findings

- The normal-operation test ran one 30-switch, 90-link PFJ topology and six fixed traffic pairs for five repetitions per policy.
- LA-SPF-MPPR achieved 546.93 Mbit/s mean aggregate receiver goodput (sample SD 1.90); LA-SPF + Potential-FF achieved 545.23 Mbit/s (SD 3.03). The paired mean change was -1.69 Mbit/s (-0.31%). This is descriptive evidence from one topology/workload only.
- Potential-FF installed 1,111 OpenFlow group entries and 2,903 buckets, compared with zero groups for the base LA-SPF policy.
- Structural local-backup coverage varied by class from 11.1% to 28.9% of tested primary-route-edge cases.
- In the paired failure trials OVS reported link-down in all 10 runs, and backup-port TX bytes were positive in all five Potential-FF runs. However, no valid failure-period TCP goodput or paired recovery latency was obtained. The Ping observation windows differed substantially, so whole-trial Ping-loss percentages are not comparable.
- The selected primary path mixed links from both planes; the predicted local Potential-FF route used Plane 1 only. This run therefore evaluates union-potential local failover, not a complete cross-plane backup strategy.

Read `derived/RESULTS_AUDIT.md` before interpreting any figure.

## Contents

- `data/raw/pff_main/`: the files extracted unchanged from the submitted RAR archive.
- `data/source/pff_main_original.rar`: original source archive.
- `data/source/potential_ff_mininet.py`: runner snapshot used for source-level audit; the archived runtime manifest did not record the script's SHA-256, so exact runtime identity is not proven by the manifest.
- `data/source/README_POTENTIAL_FF.md`: runner instructions as provided with the script.
- `scripts/analyze_pff_main.py`: reproduces all derived tables, figures, and the results audit report. It does not rerun Mininet.
- `derived/figures/`: nine figures in PNG and PDF formats.
- `derived/tables/`: CSV and Markdown tables.
- `derived/RESULTS_AUDIT.md`: complete technical report.
- `MANUSCRIPT_INSERTION.md`: conservative draft text for the paper's evaluation section.
- `notes/`: source-code and data-quality audit notes.
- `ARTIFACT_MANIFEST.json` and `SHA256SUMS.txt`: provenance and integrity checks.

## Reproduce the analysis

The original Mininet machine used Python 3.8.5 and NetworkX 3.1. Install analysis dependencies in that environment (or a compatible Python environment):

```bash
python3 -m pip install -r requirements.txt
python3 scripts/analyze_pff_main.py \
  --input data/raw/pff_main \
  --output derived
```

The script only reads the archived JSON/CSV results. It does not require root privileges, Mininet, OVS, or iperf3.

## Reproduce the Mininet run

The experiment runner itself requires the original project modules from the PFJ repository. The base routing modules were present in the research repository snapshot at commit:

`3c1f928519c17f56cfec8bbf4d2885a7999e7945`

- `adaptive_mppr_solution/adaptive_mppr.py`
- `adaptive_mppr_solution/mppr_mininet_experiment_la_spf.py`

The new runner snapshot is `data/source/potential_ff_mininet.py`; place it beside those modules in `adaptive_mppr_solution/`. Use the archived `data/raw/pff_main/manifest.json` for the exact recorded parameters.

**Important:** do not rerun the existing failure test and interpret its current Ping-loss or iperf fields as recovery measurements. The report documents the instrumentation defects and the required fixes for the next run.

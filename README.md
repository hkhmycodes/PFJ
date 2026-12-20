# Plane-Factorized Jellyfish (PFJ) and Multipath Potential Routing (MPPR)

Research code and experimental artifacts for the design, analysis, and evaluation of **Plane-Factorized Jellyfish (PFJ)** topologies and **Multi-Plane Potential Routing (MPPR)** algorithms, including the later **Load-Aware Shortest-Path-First MPPR (LA-SPF-MPPR)** revision.

This repository preserves the development of the topology generator and routing algorithms, their mathematical properties, graph-level experiments, and Mininet/Open vSwitch (OVS) packet-level evaluations. It contains both successful and negative results: the latter are retained because they motivated subsequent algorithmic changes.

> **Research status.** This repository is an evolving research and reproducibility archive, not a claim that every experiment is publication-complete. Each result must be interpreted according to its manifest, number of independent topologies, traffic workload, and measurement scope. In particular, graph-level route-load estimates are not packet-throughput measurements, and repeated workloads on one topology are not independent topology samples.

## Contents

| Directory | Purpose | Current contents/status |
|---|---|---|
| [`exp1_pfj_with_experiment2/`](exp1_pfj_with_experiment2/) | PFJ topology construction and plane-locked MPPR route-quality evaluation | Source, tests, protocols, Experiment 2 results and manifests. The full Experiment 1 v2 result set is not currently tracked here; reproduce it using the runner. |
| [`experiment_2b_union_potential/`](experiment_2b_union_potential/) | Union-Potential MPPR formulation and comparison against plane-locked routing | Theory, theorem source, implementation, tests, protocols, and a smoke-test result set. The full Experiment 2B result set is not currently tracked here. |
| [`experiment2c/`](experiment2c/) | Efficient potential-based forwarding, route-class arborescences, edge-reuse strategies, and timing analysis | Implementations, tests, algorithm notes, and experiment runners. The complete result datasets should be added alongside the code before using them as a fully reproducible published experiment. |
| [`mininet_mppr_reduced/`](mininet_mppr_reduced/) | Original packet-level Mininet/OVS evaluation of Shortest Path, ECMP-4, and MPPR-4 | Runner, logs, manifests, topology files, smoke and three-repetition full-run measurements. Historical FCT measurements require caution; see below. |
| [`adaptive_mppr_solution/`](adaptive_mppr_solution/) | LA-SPF-MPPR algorithm, archived-workload analysis, randomized route-load screening, and revised Mininet runner | Algorithm, 500-matrix graph-level screen, five-repetition Mininet run, flow-level data, manifests, and generated screening plots. |
| [`la_spf_run_audit/`](la_spf_run_audit/) | Controlled-hotspot evaluation of LA-SPF-MPPR | Fixed traffic matrix, stress-test runner, preflight output, and two-repetition Mininet smoke-test data. The five-repetition `hotspot_main` run is pending. |

## Research progression

The experiments document the following progression:

1. **PFJ topology construction.** A PFJ graph is built as the union of connected, edge-disjoint regular spanning factors. The revised random-factor generator uses sequential rejection sampling.
2. **Plane-locked MPPR.** Each route is constrained to one factor/plane and follows a strictly decreasing plane potential.
3. **Union-Potential routing.** A single potential over all reference trees permits forwarding over any physical union edge that strictly decreases the potential.
4. **Precomputed route-class arborescences.** One destination-rooted forwarding tree is installed per destination and route class, avoiding a per-packet search over admissible next hops.
5. **LA-SPF-MPPR.** Class 0 is an exact shortest-path arborescence; alternative classes are weighted, plane-aware arborescences. An ingress/controller-side selector assigns a flow to a class using estimated or reserved directed-link load subject to a hop-stretch constraint.

The original MPPR variants remain important comparison points. They are not all equivalent in their guarantees: some establish strict-potential loop freedom, but only the plane-confined construction provides the simple guarantee of one route per plane with pairwise edge-disjoint paths across distinct planes. Union-Potential and weighted arborescences do **not** generally guarantee edge-disjointness between routes.

## Algorithmic guarantees and limitations

### PFJ factorization

Let the physical graph be the union of `K` connected, `q`-regular spanning factors on the same vertex set, with pairwise-disjoint edge sets. The union is `d`-regular with `d = K q`. The current generator constructs factors by sequential rejection sampling: a proposed factor is rejected if it is disconnected or shares an edge with a previously accepted factor.

**Sampling qualification:** accepted factors are conditioned on edge-disjointness and are not independent samples after conditioning. The implementation does not claim uniform sampling over all possible factorized regular graphs. Proposal and rejection counts should be reported from the run manifest.

### Plane-locked MPPR

For a fixed destination `t` and plane `i`, the potential is formed from the minimum distance over the selected reference trees in that plane. Forwarding strictly decreases this nonnegative integer potential. Routes stay within their selected plane. Because the planes have disjoint physical edge sets, one route chosen in each plane is edge-disjoint from routes in the other planes. This property does not imply shortest paths in the full union.

### Union-Potential MPPR

The union potential is the minimum tree distance over all planes and reference trees. At any non-destination vertex, following the first edge of a tree attaining the minimum yields a physical neighbor with strictly smaller union potential. Therefore the admissible descending-neighbor set is nonempty. Any policy selecting only a strictly descending neighbor is loop-free and reaches the destination, provided all switches use a consistent topology/tree epoch.

This proof does **not** imply a constant stretch bound, shortest-path optimality, or edge-disjointness between different flows.

### Potential-based route-class arborescences

For a fixed destination and route class, each non-destination switch installs one next hop with strictly smaller class potential. Strict decrease prevents cycles; because the finite graph has a valid descending successor at every non-destination switch, forwarding reaches the destination. Edge-reuse penalties are heuristic preferences and do not establish global edge-disjointness.

### LA-SPF-MPPR

Class 0 is an exact shortest-path arborescence. Alternative classes use positive edge weights in destination-rooted weighted shortest-path trees. For weighted distance `H_(t,c)`, every selected next hop strictly decreases `H_(t,c)`, giving loop freedom within a consistent installation epoch. When weights lie in `[1, 1+epsilon]`, the weighted shortest-path construction has the corresponding `(1+epsilon)` hop-stretch upper bound relative to an unweighted shortest path. The ingress selector additionally applies the configured stretch cap and chooses a class using a greedy predicted/reserved directed-link-load objective.

The selector is a controller-assisted heuristic. It is not a globally optimal multicommodity-flow solver, a distributed congestion-control protocol, or a guarantee of globally minimum congestion. Route classes are selected at flow setup and remain fixed end-to-end in the current implementation.

For formal definitions, assumptions, proofs, and algorithm-specific caveats, consult the theory and algorithm notes in the relevant experiment directories.

## Reproducibility and software environments

**Use each run's manifest as the authoritative record of its software versions and parameters.** This repository contains experiments run in more than one Python/NetworkX environment; a single global environment is not suitable for exact replay of every topology and tie-break decision.

Known environments recorded in committed manifests include:

- Graph experiments (Experiment 2 / 2B): Python 3.14.7, NetworkX 3.7, NumPy 2.5.3, SciPy 1.18.1.
- Original and revised Mininet runs: Python 3.8.5, NetworkX 3.1, Ubuntu/Linux 5.4.0-42-generic.
- LA-SPF 500-matrix graph-level screen: NetworkX 3.6.1, as recorded in `adaptive_mppr_solution/screen_results/screen_manifest.json`.

Changing NetworkX versions can change seeded graph construction, traversal ordering, and shortest-path tie-breaking. Exact route reproduction therefore requires matching the relevant manifest's software versions as well as seeds and parameters.

### General Python setup

Each experiment directory has its own `requirements.txt` and/or `pyproject.toml`. Install dependencies from the directory you intend to run. Do not assume that installing one experiment's requirements installs all dependencies for the others.

Example for the Experiment 1/2 package:

```bash
cd exp1_pfj_with_experiment2
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pytest -q
```

### Mininet environment

The Mininet experiments require a Linux environment with Mininet, OVS, `iperf3`, `iputils-ping`, and the Python packages indicated by their manifests. Run the packet-level experiments inside the Mininet VM, not in Windows directly.

Typical system packages on Ubuntu:

```bash
sudo apt update
sudo apt install -y mininet openvswitch-switch iperf3 iputils-ping
```

Before a run, clean up old Mininet state:

```bash
sudo mn -c
```

## Reproducing the experiments

The following commands are examples. Consult each directory's README and experiment protocol for the complete options and interpretation of every output field.

### Experiment 1 — PFJ topology comparison

```bash
cd exp1_pfj_with_experiment2
python -m pip install -r requirements.txt
python -m pytest -q
python experiments/run_experiment1.py \
  --sizes 50,100,200,500 \
  --degree 6 --planes 2 --repeats 20 \
  --source-samples 50 --bisection-restarts 5 \
  --out results/experiment1_v2
python experiments/summarize_experiment1.py \
  results/experiment1_v2/topology_metrics.csv \
  --output results/experiment1_v2/summary_metrics.csv
```

The bisection value is a heuristic from multiple Kernighan–Lin restarts, not an exact minimum bisection. The sampled diameter value is a lower bound when the exact diameter is not computed. The experiment compares sampled graph ensembles; it does not establish distributional equivalence between PFJ and conventional random regular graphs.

### Experiment 2 — Plane-locked MPPR route quality

From `exp1_pfj_with_experiment2/`:

```bash
python experiments/run_experiment2.py \
  --sizes 50,100,200,500 --degree 6 --planes 2 \
  --m-values 1,2,4,8 --repeats 20 \
  --source-samples 50 --out results/experiment2
python experiments/summarize_experiment2.py results/experiment2
```

The independent statistical unit is the graph trial, not an individual source-destination pair.

### Experiment 2B — Union-Potential MPPR

```bash
cd ../experiment_2b_union_potential
python -m pip install -r requirements.txt
python -m pytest -q
python experiments/run_experiment2b.py \
  --sizes 50,100,200,500 --degree 6 --planes 2 \
  --m-values 1,2,4,8 --repeats 20 \
  --source-samples 50 --flows-per-pair 2 \
  --out results/experiment2b
python experiments/summarize_experiment2b.py results/experiment2b
```

The currently tracked `results/experiment2b_smoke/` is a smoke configuration, not the full configuration above.

### Experiment 2C — Route-class arborescences and implementation study

```bash
cd ../experiment2c
python -m pip install -r requirements.txt
python -m pytest -q
python experiments/run_experiment2c.py \
  --sizes 500 --degree 6 --planes 2 --m-values 8 \
  --arborescence-classes 2,4,8 --repeats 1 \
  --source-samples 20 --destination-samples 100 \
  --flows-per-pair 8 --edge-penalty 6 \
  --out results/pilot_n500
python experiments/summarize_experiment2c.py results/pilot_n500
```

This is a pilot configuration. For publication-grade statistical comparisons, use multiple independent graph trials and aggregate at the graph-trial level. The directory's README documents additional smoke and timing commands.

### Experiment 3 — Original MPPR Mininet baseline

The original runner is retained to reproduce the first packet-level comparison:

```bash
cd ../mininet_mppr_reduced
sudo mn -c
sudo python3 mppr_mininet_experiment.py \
  --switches 30 --flows 6 --repeats 3 --duration 8 \
  --ping-count 80 --fct-mb 16 --bw 100 --delay 1ms \
  --seed 20261219 --out results_mininet_reproduced
```

The archived three-repetition run is in `results_mininet_full/`. **FCT requires caution:** the earlier fixed-size transfer measurements did not consistently verify receipt of the requested payload. Do not interpret those elapsed times as validated fixed-size FCT without checking sender/receiver byte completion. The original run also measured ping during TCP traffic; consult its methodology notes before interpreting RTT.

### LA-SPF-MPPR — Randomized graph-level screening

```bash
cd ../adaptive_mppr_solution
python3 -m pip install -r requirements.txt
python3 screen_adaptive_mppr.py \
  --input input --out screen_results --trials 500
python3 run_archived_workloads.py \
  --input input --out archived_assignment_results.csv
```

The committed screen evaluates 500 randomly generated six-flow traffic matrices on **one fixed 30-switch topology**. It is a route-load screening study, not a 500-topology evaluation and not packet-throughput evidence. The raw trial rows, summary, manifest, and screening plots are stored in `screen_results/`.

### LA-SPF-MPPR — Five-repetition Mininet run

The committed five-repetition Mininet output is in `adaptive_mppr_solution/la_spf_mppr_run/`. To reproduce it:

```bash
sudo mn -c
sudo python3 mppr_mininet_experiment_la_spf.py \
  --switches 30 --flows 6 --repeats 5 --duration 10 \
  --ping-count 20 --bw 100 --delay 1ms \
  --max-queue-size 100 --flow-demand-mbps 90 \
  --route-epsilon 1.5 --stretch-cap 1.25 \
  --out la_spf_mppr_run_reproduced
```

The run uses one fixed topology and five traffic repetitions. This is not five independent topology samples. The manifest documents the centrally computed static OpenFlow 1.3 forwarding rules. The experiment does not measure distributed control-plane convergence or hardware-switch performance. Fixed-size FCT is intentionally omitted until transfer-completion accounting is validated.

### Experiment 4 — Controlled-hotspot LA-SPF-MPPR test

The fixed traffic matrix and stress-test runner are in `la_spf_run_audit/`. First perform route-level validation:

```bash
cd ../la_spf_run_audit
python3 mppr_mininet_experiment_la_spf_stress.py \
  --validate-only --switches 30 --seed 20261219 \
  --flows 6 --pairs-file hotspot_pairs.csv \
  --flow-demand-mbps 90 --bw 100 \
  --route-epsilon 1.5 --stretch-cap 1.25 \
  --out hotspot_validation_reproduced
```

Then run the two-repetition smoke test:

```bash
sudo mn -c
sudo python3 mppr_mininet_experiment_la_spf_stress.py \
  --switches 30 --seed 20261219 \
  --flows 6 --pairs-file hotspot_pairs.csv \
  --repeats 2 --duration 10 --ping-count 20 \
  --bw 100 --delay 1ms --max-queue-size 100 \
  --flow-demand-mbps 90 --route-epsilon 1.5 --stretch-cap 1.25 \
  --out hotspot_smoke_reproduced
```

The committed `hotspot_smoke/` contains a two-repetition packet-level smoke test, while `hotspot_validation/` contains graph-level preflight output. The five-repetition `hotspot_main/` run is pending. This is an intentionally selected stress matrix, not a random workload sample. Repeating it on one topology does not establish generalization; independent topologies and traffic matrices are also required.

## Results and interpretation policy

When reporting any result from this repository:

1. Identify the exact experiment directory, manifest, source revision, and output dataset.
2. Distinguish graph-level route calculations from Mininet packet-level measurements.
3. Report the number of independent graph topologies separately from the number of traffic repetitions.
4. Use the graph trial as the statistical unit when graph trials are the independent samples. Do not treat correlated pairs from one graph as independent replicates.
5. Report the PFJ factor sampler's rejection effort and its conditional sampling procedure.
6. Distinguish measured edge-disjointness from a formal edge-disjointness guarantee.
7. Distinguish the ECMP-style deterministic route-class approximation used here from a native OVS `SELECT` group implementation.
8. State that current Mininet evaluations use centrally computed, static OpenFlow 1.3 rules; they do not evaluate a distributed control plane, convergence, controller scalability, hardware-switch performance, or failure-recovery time.
9. Do not claim that lower maximum link utilization alone means better load balancing; inspect delivered throughput, retransmissions, queue/drop counters, and the measurement interval as well.
10. Treat the original FCT measurements as unvalidated until the receiver confirms the complete requested payload.

## Repository hygiene and current omissions

- Python bytecode/cache files (`__pycache__/`, `*.pyc`) are generated artifacts and should not be committed. A root `.gitignore` should exclude them.
- ZIP files duplicating directories already committed to Git are generally unnecessary; prefer the extracted source and data directories.
- The complete research-audit PDF/LaTeX package is intentionally **not** included in this public repository at present. The research audit is maintained separately while the final journal article is being prepared.
- The repository currently has no root `LICENSE` file. Public availability on GitHub does not by itself grant permission to reuse, modify, or redistribute the code. Add an explicit license before describing the repository as open-source software.
- A consolidated top-level plotting suite for every historical experiment is not yet present. Existing generated screening plots are under `adaptive_mppr_solution/screen_results/`; experiment-specific plotting scripts should be added next to their data and linked here when available.
- Experiment 1 v2, full Experiment 2B, and full Experiment 2C datasets should be archived with their manifests if their numerical results are to be reproduced directly from this repository.

## Citation

Until a paper or DOI is available, cite the repository URL and the exact commit used:

`https://github.com/hkhmycodes/PFJ`

For reproducibility, include the commit hash (and the relevant experiment manifest) in any derived report. A `CITATION.cff` file and release tag can be added when the project has a stable archival version.

## Contact

For questions about the implementation or experimental artifacts, please use the GitHub Issues page:

<https://github.com/hkhmycodes/PFJ/issues>

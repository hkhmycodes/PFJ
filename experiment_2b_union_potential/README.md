# Plane-Factorized Jellyfish / MPPR Research Code

This bundle contains the topology generator used in Experiments 1 and 2,
Plane-Locked MPPR, and the new Union-Potential formulation and Experiment 2B.

## Main entry points

- Experiment 1: `experiments/run_experiment1.py`
- Experiment 2 (Plane-Locked MPPR): `experiments/run_experiment2.py`
- Experiment 2B (Plane-Locked vs Union-Potential): `experiments/run_experiment2b.py`
- Union-Potential mathematical formulation: `UNION_POTENTIAL_THEORY.md`
- Publication-ready theorem block: `theory/union_potential_theorem.tex`
- Experiment 2B protocol: `EXPERIMENT_2B_PROTOCOL.md`

## Install and test (Windows CMD)

```cmd
python -m pip install -r requirements.txt
set PYTHONPATH=src
python -m pytest -q
```

## Run Experiment 2B smoke configuration

```cmd
python experiments\run_experiment2b.py --sizes 50 --degree 6 --planes 2 --m-values 1,2,4,8 --repeats 2 --source-samples 5 --flows-per-pair 2 --out results\experiment2b_smoke
python experiments\summarize_experiment2b.py results\experiment2b_smoke
```

## Run full Experiment 2B

Use the same dependency versions as the previous Experiment 2 manifest (in
particular NetworkX 3.7) to reproduce exactly the same random graph and tree
samples from the same seeds:

```cmd
python experiments\run_experiment2b.py --sizes 50,100,200,500 --degree 6 --planes 2 --m-values 1,2,4,8 --repeats 20 --source-samples 50 --flows-per-pair 2 --out results\experiment2b
python experiments\summarize_experiment2b.py results\experiment2b
```

Add `--save-pairs` to save detailed source-destination records. The full
configuration can be computationally intensive because it evaluates multiple
flow instances under three route-set algorithms for every sampled pair.

## Important mathematical scope

Union-Potential proves (for a consistent topology/tree epoch):

- a strictly descending next-hop exists at every non-destination node;
- any forwarding choice among strictly descending neighbors is loop-free;
- the packet reaches the destination in at most its initial Union-Potential.

It does **not** prove shortest-path optimality, a constant stretch bound, or
edge-disjointness between different Union-Potential flows. Experiment 2B
measures route stretch, edge overlap, distinct paths, and plane transitions.

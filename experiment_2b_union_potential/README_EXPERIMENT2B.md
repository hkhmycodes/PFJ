# Experiment 2B — Union-Potential MPPR

## Goal

Compare the previous **Plane-Locked MPPR** with two forwarding policies that
use one potential over the full PFJ union:

1. `union_steepest`: choose the lowest-potential admissible neighbor;
2. `union_flow_hash`: choose among all strictly descending neighbors using a
   deterministic per-flow hash.

Both Union-Potential policies use the same potential and satisfy the same
strict-decrease condition. The second policy is included to investigate
whether selecting among all admissible next-hops creates useful route
variation. It has no edge-disjointness guarantee.

## Mathematical formulation

For connected spanning factors `G_i=(V,E_i)`, pairwise edge-disjoint, and
`m` spanning reference trees `T_{i,j}` per plane:

```text
Phi_U(v,t) = min over all i=1..K and j=1..m of dist_T(i,j)(v,t)
A_U(v,t)  = {u in N_G(v) : Phi_U(u,t) < Phi_U(v,t)}
```

For every `v != t`, take a tree attaining the minimum at `v` and follow its
first edge toward `t`. That edge belongs to the physical union and reduces
that tree distance by exactly one. Since `Phi_U` is the minimum over all
trees, the neighbor's union potential is strictly smaller. Therefore
`A_U(v,t)` is nonempty.

Any policy that selects only from `A_U(v,t)` strictly decreases a
non-negative integer at every hop. Since only the destination has potential
zero, every route reaches the destination without a loop and uses at most
`Phi_U(source,t)` hops.

**The theorem requires a consistent topology/tree epoch at all forwarding
switches.** It does not imply shortest-path optimality, a constant stretch
bound, or edge-disjointness between different Union-Potential flows. See
`UNION_POTENTIAL_THEORY.md` and `theory/union_potential_theorem.tex`.

## What Experiment 2B measures

For each source-destination pair and each nested `m`:

- the original plane-locked route set (one route in every plane);
- Union-Steepest routes for several stable flow IDs;
- Union-FlowHash routes for the same flow IDs.

Metrics include route hops, stretch against the exact shortest path in the
same PFJ union, plane transitions, number of planes used, pairwise edge-set
Jaccard overlap, edge-disjoint route-pair fraction, and number of distinct
routes. Every generated route is checked for destination reachability,
physical-edge membership, strict potential decrease, loop freedom, and the
potential hop bound.

The independent statistical unit is the PFJ graph trial. Source-destination
pairs and flow IDs are aggregated within each graph before confidence
intervals are calculated.

## Reproduce Experiment 2's PFJ samples

Experiment 2's manifest records NetworkX 3.7. Use the same dependency versions
and master seed to reproduce its graph samples and BFS trees exactly. If your
NetworkX version differs, the runner warns that regenerated topology samples
may differ; comparisons among algorithms *within the same Experiment 2B run*
remain paired and valid.

## Windows CMD

From the `exp1_pfj` directory:

```cmd
python -m pip install -r requirements.txt
set PYTHONPATH=src
python -m pytest -q
```

### Small smoke test

```cmd
python experiments\run_experiment2b.py --sizes 50 --degree 6 --planes 2 --m-values 1,2,4,8 --repeats 2 --source-samples 5 --flows-per-pair 2 --out results\experiment2b_smoke
python experiments\summarize_experiment2b.py results\experiment2b_smoke
```

### Main run, compatible with Experiment 2's sampling plan

```cmd
python experiments\run_experiment2b.py --sizes 50,100,200,500 --degree 6 --planes 2 --m-values 1,2,4,8 --repeats 20 --source-samples 50 --flows-per-pair 2 --out results\experiment2b
python experiments\summarize_experiment2b.py results\experiment2b
```

To save per-pair/per-algorithm rows (potentially large), add `--save-pairs`.
To suppress the NetworkX-version replay warning, pass `--warn-networkx-version ""`.

## Output files

- `replicate_metrics.csv`: one row per graph trial, `m`, and algorithm;
- `summary_metrics.csv`: means, standard deviations, and 95% t intervals across
  independent graph trials;
- `route_integrity.csv`: route-check counters;
- `tree_manifest.csv`: deterministic tree roots and seeds;
- `sampling_stats.csv`: factor-sampler proposals and rejections;
- `run_manifest.json`: versions, seeds, assumptions, and metric definitions;
- `pair_details.csv`: optional detailed per-pair results.

## Interpretation

A shorter union route is not automatically a better multipath design. If
Union-Potential lowers stretch but causes route sets from different flows to
share most links, it may reduce path diversity. Conversely, if it improves
stretch while retaining low pairwise edge overlap and multiple plane
transitions, it may offer a better balance than Plane-Locked forwarding.

The experiment does not measure congestion, flow completion time, packet loss,
control-plane overhead, or Mininet performance. Those belong to later
experiments after the forwarding architecture is selected.

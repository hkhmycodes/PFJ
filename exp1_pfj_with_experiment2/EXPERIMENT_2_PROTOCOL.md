# Experiment 2 — Multi-Plane Potential Routing Quality

## Objective

Measure the route quality produced by the proposed proactive potential-based
forwarding rule on the `RandomFactors_PFJ` samples used by Experiment 1. The
experiment varies the number of reference BFS trees per plane and compares the
resulting MPPR routes with exact shortest paths in the same plane and in the
full PFJ union.

This is a graph-level routing experiment. It does not measure packet-level
performance, congestion, control-plane message volume, or Mininet behavior.

## Routing rule

For each plane `G_i`, construct `m_max` randomized BFS spanning trees
`T_{i,1}, ..., T_{i,m_max}`. Roots are distinct and sampled uniformly without
replacement from the vertices; neighbor visitation order is randomized using
recorded deterministic seeds.

For destination `t` and a requested tree count `m`, define

`Phi_m(v,t) = min_{1 <= j <= m} d_{T_{i,j}}(v,t)`.

At current node `v`, forward to a neighbor `u` satisfying

`Phi_m(u,t) < Phi_m(v,t)`.

Among eligible neighbors, choose one with minimum potential (steepest descent).
Ties are resolved with a stable pseudo-random priority derived from the master
seed, plane, source, destination, current node, and candidate neighbor. This
makes the path deterministic and flow-stable for a fixed run.

The compared `m` values use nested prefixes of the same tree sequence:
`m in {1,2,4,8}` by default. Thus differences between `m` values are paired.

## Mathematical properties checked by the implementation

For any connected plane and any spanning tree `T_j`, consider a tree `T_j*`
that attains `Phi_m(v,t)`. The first neighbor `u` on the unique `T_j*` path from
`v` to `t` is also a plane neighbor, and

`d_Tj*(u,t) = d_Tj*(v,t) - 1 = Phi_m(v,t) - 1`.

Therefore `Phi_m(u,t) <= Phi_m(v,t)-1`, so at least one strictly descending
neighbor always exists. Every forwarding step strictly decreases a
non-negative integer potential. Hence the route is loop-free, reaches `t`,
and its hop count is at most `Phi_m(s,t)`. The runner checks these invariants
for every generated route.

Each route remains entirely within its plane. Since plane edge sets are
pairwise disjoint, the routes computed for the same source-destination pair in
different planes are edge-disjoint. This is also checked for every sampled
pair.

## Compared quantities

For every sampled source and every destination:

1. **MPPR route in each plane**, for each requested `m`.
2. **Exact shortest path in the same plane** — the proper plane-level
   denominator for plane stretch.
3. **Exact shortest path in the PFJ union** — the fabric-level shortest-path
   denominator for union stretch.
4. **Exact shortest path in an independently generated conventional RRG** —
   reported only as a topology-level reference. It is not a per-pair stretch
   denominator because it is a different graph.

The runner also reports:

- mean route length over all planes (equivalent to uniform plane selection in
  expectation);
- a deterministic hash-selected plane per source-destination flow;
- an oracle best-plane route (minimum route length across planes), clearly
  labelled as an oracle rather than a deployable selection policy.

## Hypotheses

- **H2.1 — Feasible forwarding:** every connected plane offers at least one
  strictly descending next hop for every non-destination node and destination.
  This is proved mathematically; the experiment checks implementation
  correctness exhaustively over its sampled queries.
- **H2.2 — Loop freedom and bounded route length:** every route is loop-free
  and has at most `Phi_m(source,destination)` hops. This is proved
  mathematically and checked per route.
- **H2.3 — Cross-plane path independence:** routes computed in different
  planes for the same pair are edge-disjoint. This follows from factor edge
  disjointness and plane-constrained forwarding; the implementation checks it.
- **H2.4 — Reference-tree benefit:** increasing `m` reduces or preserves the
  initial potential bound, because `Phi_m` is the minimum over a nested,
  increasing set of trees. This is a mathematical monotonicity result. Actual
  route length is measured and is **not** assumed to be monotone in `m`.
- **H2.5 — Practical route quality:** increasing `m` may reduce realized
  path length and/or stretch, but the magnitude and consistency of any
  improvement are empirical questions.
- **H2.6 — Plane restriction cost:** plane-constrained routes incur some
  stretch relative to shortest paths in the full PFJ union. The experiment
  quantifies this cost; no preset acceptable threshold is assumed.

## Experimental design

- Topologies: `RandomFactors_PFJ` generated with the same seed offsets as
  Experiment 1 v2, plus conventional connected random `d`-regular graphs as a
  separate topology-level reference.
- Defaults: `N in {50,100,200,500}`, `d=6`, `K=2`, `q=3`.
- Repeats: 20 independently generated graph instances per size.
- Sources: 50 uniformly sampled source vertices per graph; every other vertex
  is used as a destination.
- `m`: nested values `{1,2,4,8}`.
- The same sampled source-destination pairs are used for every `m` and every
  plane within a graph replicate.
- The graph replicate, not an individual source-destination pair, is the
  independent statistical unit. Summary confidence intervals are calculated
  across graph replicates.

## Outputs

- `per_plane_metrics.csv`: graph-replicate, plane, and `m` level route metrics.
- `pair_summary.csv`: graph-replicate and `m` level metrics combining planes.
- `tree_manifest.csv`: roots and deterministic seeds for each reference tree.
- `sampling_stats.csv`: factor-generation proposal and rejection statistics.
- `route_integrity.csv`: route counts and invariant-violation counts.
- `summary_metrics.csv`: means, standard deviations, and 95% t confidence
  intervals across independent graph replicates.
- `per_plane_summary.csv`: replicate-averaged plane metrics and confidence
  intervals.
- `pair_details.csv`: optional detailed pair-level data (`--save-pairs`).
- `run_manifest.json`: software versions, seeds, configuration, and metric
  definitions.

## Interpretation cautions

- `mean_hash_selected_stretch_vs_pfj_union` and
  `mean_hash_selected_stretch_vs_selected_plane` are valid per-pair ratios
  because numerator and denominator refer to the same PFJ graph or plane.
- The conventional RRG shortest-path mean is an independent topology
  reference, not a stretch denominator for PFJ paths.
- The best-plane result is an oracle lower bound and must not be presented as
  the performance of the hash-selection rule.
- The theorem proves existence of a descending neighbor and a hop-count bound;
  it does not prove shortest-path optimality or low stretch.
- The experiment fixes a deterministic steepest-descent policy. Congestion-
  aware next-hop selection and data-plane behavior are deferred to the Mininet
  experiment.

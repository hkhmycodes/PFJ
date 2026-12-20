# Experiment 2B Protocol

## Research question

Can a single Union-Potential over all reference trees preserve the proven
strict-descent/loop-free property while reducing the stretch penalty caused by
confining every route to one plane? If so, what edge overlap and plane
transition cost accompanies that reduction?

## Hypotheses

- **H2B.1 (proved):** every non-destination node has at least one neighbor with
  strictly smaller Union-Potential.
- **H2B.2 (proved):** any forwarding policy selecting only strictly descending
  neighbors is loop-free, reaches the destination in a consistent topology
  epoch, and uses no more than the initial Union-Potential number of hops.
- **H2B.3 (measured):** Union-Steepest and/or Union-FlowHash reduce route stretch
  relative to Plane-Locked MPPR when measured against exact shortest paths in
  the same PFJ union.
- **H2B.4 (measured):** Union-FlowHash provides more distinct routes or lower
  pairwise edge overlap than Union-Steepest. This is not guaranteed.
- **H2B.5 (measured):** the route-length improvement, if any, is accompanied by
  a quantifiable number of plane transitions and a measurable edge-overlap
  trade-off.

## Fair comparison

- Regenerate PFJ samples with Experiment 2's seed derivation and factor sampler.
- Regenerate the same BFS trees with the same roots, tree seeds and nested
  prefixes `m in {1,2,4,8}`.
- Use the same source sampling and all-destination set for every algorithm.
- Use exact union shortest-path distance for every route's stretch denominator.
- Aggregate source-destination pairs and flow IDs within each graph trial;
  compute confidence intervals across graph trials only.

## Algorithms

- **Plane-Locked:** the Experiment-2 route in each individual plane. The set
  contains `K` alternatives with structural edge-disjointness.
- **Union-Steepest:** one union potential; choose the minimum-potential
  admissible neighbor, with flow-hash tie-breaking.
- **Union-FlowHash:** one union potential; choose among every strictly
  descending neighbor with a flow-specific stable hash.

## Metrics

Primary: mean and p95 route hops, mean and p95 stretch relative to union
shortest paths.

Diversity/structure: distinct route count, pairwise undirected-edge Jaccard
overlap, edge-disjoint route-pair fraction, number of planes used per route,
plane-transition count, and fraction of routes crossing planes.

Correctness: destination reachability, physical-edge membership, repeated
vertices, strict potential decrease, and route length versus initial potential.

## Experimental scope

The experiment evaluates graph-level routes only. It does not measure packet
forwarding, congestion-aware decisions, failure recovery, control-plane state,
or control-message volume.

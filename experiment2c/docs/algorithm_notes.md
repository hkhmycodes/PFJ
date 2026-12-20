# Algorithm and Complexity Notes

## A. Union-Potential safety invariant

For connected spanning reference trees `T_(i,j)` over the PFJ factors, define for destination `t`:

`Phi_U(v,t) = min_(i,j) d_T(i,j)(v,t)`.

For every non-target vertex `v`, choose a tree attaining the minimum. The first neighbor `u` on that tree's path from `v` to `t` satisfies:

`Phi_U(u,t) <= d_T(u,t) = Phi_U(v,t) - 1`.

Thus every non-target vertex has a strictly descending neighbor. Restricting every forwarding hop to a neighbor with lower potential gives loop freedom and delivery.

## B. Compiled successor index

For fixed destination `t` and potential `Phi_t`, define:

`Succ_t(v) = {u in N(v) : Phi_t(u) < Phi_t(v)}`.

Computing these lists costs `O(E)` once per destination/potential. A route then follows precompiled lists without rescanning the graph adjacency. With a stable flow hash, each hop performs a constant-time candidate selection from the compiled list, so route execution is `O(L)` for a route of `L` hops.

## C. Edge-Repulsion

For a batch of paths for one source-destination pair, maintain `c(e)`, the number of earlier selected paths using undirected edge `e`. At node `v`, choose from `Succ_t(v)` by minimizing:

`Phi_t(u) + lambda*c({v,u})`.

All choices remain strictly descending. Therefore loop freedom and delivery remain guaranteed. The rule is greedy: it encourages but does not guarantee edge-disjointness. For fixed degree `d`, one route costs `O(L*d)`; a batch of `F` routes costs `O(F*L*d)`.

## D. Destination-rooted potential arborescences

For route class `c`, choose one plane-specific potential:

`Phi_c(v,t) = Phi_(c mod K)(v,t)`.

For every `v != t`, select exactly one physical union neighbor `f_c(v,t)` satisfying:

`Phi_c(f_c(v,t),t) < Phi_c(v,t)`.

The directed graph containing arcs `v -> f_c(v,t)` has one outgoing arc from every non-target vertex and none from `t`. Since the potential strictly decreases along every arc, the directed graph has no cycle. Every walk must terminate; the only vertex with no outgoing arc is `t`. Therefore every vertex reaches `t`, and the selected arcs form a destination-rooted in-arborescence.

A packet that keeps route class `c` fixed follows this arborescence. Its forwarding operation is one FIB lookup per hop; no per-hop potential evaluation or route search is required.

The proof is independent for each route class. It does **not** imply that arborescences from different classes are edge-disjoint.

### Sufficient condition for edge-disjoint arborescences

Suppose classes are built sequentially. If, at every vertex `v != t`, each later class has at least one descending neighbor whose undirected edge has not been selected by any earlier class, and the builder always chooses an unused descending edge, then the selected arborescences are pairwise edge-disjoint.

This is a sufficient condition, not a general guarantee. If a vertex has no unused descending edge, the implementation must reuse an edge to preserve delivery. The `fallback_nodes` diagnostic records exactly these cases for strict-avoid mode.

## E. Complexity and state

Let `N` be switches, `E` physical links, `K` planes, `m` reference trees per plane, `C` route classes and `R` destination prefixes.

Per destination:

- Potential construction from `K*m` spanning trees: `O(K*m*N)`.
- Successor index for all union and plane-specific potentials: `O((K+1)*E)` per selected `m` (used by dynamic policies).
- Build `C` arborescences: `O(C*E)` because every node scans its bounded-degree union adjacency once per class.
- Route forwarding on installed arborescences: `O(L)` path traversal in the software evaluator and one next-hop FIB lookup per hop in a switch.

For all `R` destinations, potential and arborescence work is `O(R*(K*m*N + C*E))`, ignoring the shared generation of reference trees. For bounded-degree PFJ, `E=Theta(N)`.

Each switch stores one local next-hop per `(destination, route class)`, so its FIB has `O(C*R)` entries. A route-class identifier needs `ceil(log2 C)` bits if explicitly carried; alternatively, the ingress can derive the class from a stable flow hash and encode it in an implementation-specific forwarding metadata field.

This accounting does not prove asymptotic superiority to Link-State. Link-State stores an `O(E)` LSDB and an `O(R)` FIB at each router. The arborescence design changes the representation and makes the data-plane decision constant-time, but the total topology dissemination, potential dissemination, FIB installation and update costs must still be compared fairly.

## F. Streaming and memory

The runner processes one destination at a time and writes target-level output incrementally. It avoids caching all destinations' potential vectors. With `S` sampled sources, the source-to-all-destination reference maps occupy `O(S*N)` memory; potential snapshots and temporary indexes are bounded by `O(K*m*N + K*E)` for the active destination (with an additional constant factor for the selected `m` snapshots).

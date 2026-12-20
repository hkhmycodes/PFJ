# Union-Potential MPPR: Mathematical Formulation and Proof

## 1. Model

Let the PFJ fabric be an undirected graph

\[
G=(V,E), \qquad E=\dot\bigcup_{i=1}^{K} E_i,
\]

where each plane \(G_i=(V,E_i)\) is connected and spanning. The disjoint union notation means that the plane edge sets partition the physical edge set. For each plane, construct \(m\) spanning reference trees

\[
T_{i,1},\ldots,T_{i,m}, \qquad E(T_{i,j})\subseteq E_i.
\]

All trees and labels used by a forwarding decision must belong to the same topology epoch.

## 2. Union potential

For destination \(t\in V\), define

\[
\boxed{\Phi_U(v,t)=\min_{1\le i\le K}\;\min_{1\le j\le m}
 d_{T_{i,j}}(v,t).}
\]

The union admissible-neighbor set is

\[
\mathcal A_U(v,t)=\{u\in N_G(v):\Phi_U(u,t)<\Phi_U(v,t)\}.
\]

A forwarding policy may choose any element of \(\mathcal A_U(v,t)\). Two policies are evaluated:

* **Union-Steepest:** choose an admissible neighbor with minimum \(\Phi_U(u,t)\), breaking ties with a stable flow hash.
* **Union-FlowHash:** use a stable flow-specific hash to choose among all admissible neighbors, without requiring the smallest potential among them.

The hash only selects among admissible neighbors; it never relaxes the strict-decrease condition.

## 3. Lemma: a descending neighbor always exists

**Lemma.** For every \(v\ne t\), \(\mathcal A_U(v,t)\ne\varnothing\).

**Proof.** Since the set of reference trees is finite, some tree \(T^*=T_{i^*,j^*}\) attains the minimum defining \(\Phi_U(v,t)\). Let \(u\) be the first vertex after \(v\) on the unique \(v\)-to-\(t\) path in \(T^*\). Then \((v,u)\in E(T^*)\subseteq E_{i^*}\subseteq E\) and

\[
d_{T^*}(u,t)=d_{T^*}(v,t)-1=\Phi_U(v,t)-1.
\]

By the definition of the minimum over all reference trees,

\[
\Phi_U(u,t)\le d_{T^*}(u,t)=\Phi_U(v,t)-1<\Phi_U(v,t).
\]

Thus \(u\in\mathcal A_U(v,t)\). \(\square\)

## 4. Theorem: loop freedom and guaranteed delivery

**Theorem.** Suppose every forwarding switch uses the same destination \(t\), the same factor/tree set, and a consistent topology epoch. If every hop \(v\to u\) is selected from \(\mathcal A_U(v,t)\), then the resulting route is loop-free, reaches \(t\), and has at most \(\Phi_U(s,t)\) hops when initiated at \(s\).

**Proof.** At each forwarding hop,

\[
\Phi_U(v_{r+1},t)\le \Phi_U(v_r,t)-1.
\]

The potential is a non-negative integer. Moreover, because every reference tree spans \(V\), \(\Phi_U(v,t)=0\) if and only if \(v=t\). By the lemma, every non-destination vertex has at least one admissible next hop. Therefore forwarding cannot stop at a non-destination vertex, and the strictly decreasing sequence must reach the unique zero-potential vertex \(t\).

A loop would require a vertex to be revisited, which would require its potential to return to an earlier value. This contradicts strict decrease. Since the potential decreases by at least one per hop from \(\Phi_U(s,t)\) to zero, the route uses at most \(\Phi_U(s,t)\) hops. \(\square\)

## 5. Corollaries and non-claims

### 5.1 Potential monotonicity in the number of trees

If the reference-tree sets are nested as \(m\) increases, then

\[
\Phi_U^{(m+1)}(v,t)\le \Phi_U^{(m)}(v,t)
\]

for every vertex and destination. This is a mathematical property of the potential bound. It does **not** imply that the realized route length under either neighbor-selection policy is monotone in \(m\), because the set and ranking of admissible neighbors may change.

### 5.2 No automatic edge-disjointness

Unlike Plane-Locked MPPR, Union-Potential routes may use edges from multiple planes. Two flow instances may share physical edges. Therefore the construction guarantees loop freedom and delivery, but does not guarantee that different Union-Potential routes are edge-disjoint. Experiment 2B measures edge overlap, distinct routes, and plane transitions rather than assuming disjointness.

### 5.3 No shortest-path or constant-stretch guarantee

The theorem gives \(L(s,t)\le\Phi_U(s,t)\), not \(L(s,t)=d_G(s,t)\). A small stretch relative to the union shortest path is an empirical property to be measured. The current proof does not establish a constant stretch bound independent of \(N\).

### 5.4 Epoch consistency

The theorem is a static-epoch forwarding guarantee. If nodes use inconsistent tree labels during topology changes, the strict-decrease argument may no longer apply to the values actually used at successive hops. A practical implementation must use epoch-consistent labels, versioned updates, or an equivalent safe transition mechanism.

# Conservative manuscript text (draft)

The following text is safe to adapt into the evaluation section, provided it is accompanied by the stated scope and limitations. It deliberately does not claim successful failover recovery.

## Normal-operation performance and forwarding-state cost

We evaluated the Potential-Guided Fast-Failover extension on a 30-switch PFJ instance comprising two connected, edge-disjoint 3-regular spanning factors. Six fixed source–destination flows were run concurrently over five repetitions, with policy order randomized between repetitions. The original LA-SPF-MPPR configuration achieved a mean aggregate receiver goodput of 546.93 Mbit/s (sample standard deviation 1.90 Mbit/s), while the Potential-FF configuration achieved 545.23 Mbit/s (sample standard deviation 3.03 Mbit/s). The paired mean difference was −1.69 Mbit/s (−0.31%). Thus, on this single topology and traffic matrix, enabling the local fast-failover groups did not materially change normal-operation aggregate goodput. This observation is descriptive and does not establish statistical non-inferiority or general performance across PFJ instances.

The Potential-FF configuration installed 1,111 group entries containing 2,903 buckets, in addition to 3,642 flow entries. The base LA-SPF-MPPR configuration installed the same number of flow entries but no group entries. This highlights a non-negligible forwarding-state cost for preinstalling potential-preserving alternatives.

## Structural availability of local alternatives

The potential-successor analysis examined 870 destination/switch forwarding states per route class. Depending on the class, 20.6%–48.2% of forwarding states admitted more than one tight potential-preserving next hop. When measured over the primary-route-edge failure cases, local backup coverage ranged from 11.1% to 28.9%. Where a local alternative existed, mean backup stretch ranged from 1.009 to 1.091 across the four classes, while the maximum observed stretch ranged from 1.333 to 1.667. These results show that potential-preserving alternatives are available selectively rather than for every route edge.

## Controlled link-failure test and limitations

A controlled link-down test was performed for flow 27→12, route class 1, after disabling link 27–3 at switch 27. OVS reported the selected interface down in all ten paired trials. The nominated backup egress port recorded positive transmitted-byte deltas in all five Potential-FF trials (294–490 bytes), whereas the no-FF trials recorded zero bytes on that port. This is evidence of backup-port egress activity, but not by itself proof of end-to-end packet delivery or TCP recovery. The failure-phase iperf3 measurements were invalid: no-FF clients timed out and were killed, while Potential-FF clients received a server-busy error. Ping observation windows also differed (362–363 probes for no-FF versus 69–72 for Potential-FF), making the recorded whole-trial loss percentages incomparable. Consequently, no claim about recovery latency, TCP goodput during failure, or end-to-end resilience is made from this failure test.

## Relation to PFJ planes

For the selected test case, the primary path 27→3→21→12 used two links from Plane 1 and one link from Plane 0. The predicted local Potential-FF path 27→25→22→12 used Plane 1 links only. The evaluated routes were computed over the union graph using plane-aware edge weights; they were not constrained to one plane. Therefore, this experiment does not evaluate a complete cross-plane backup route or establish plane-disjoint failover.

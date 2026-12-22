# Changes from the previous runner

1. Fixed the invalid fractional `ping -w` deadline sent to Ubuntu 20.04's iputils-ping 20190709.
2. Set C locale for the fractional ping interval.
3. Added ping process liveness and summary validation/diagnostics.
4. Added OVS FF group and per-bucket statistics before/during link failure.
5. Added explicit bidirectional PA-PFF pass fields.
6. Added unconditional link restoration and incremental failure CSV writes.
7. Added offline tests for integer-deadline generation, ping summary parsing, and OVS bucket-counter parsing.

The routing algorithms, candidate paths, stretch cap, policy list, PFJ topology, and normal-operation measurement logic are unchanged.

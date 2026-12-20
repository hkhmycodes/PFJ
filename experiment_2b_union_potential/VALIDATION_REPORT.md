# Experiment 2B implementation validation

This is a software-validation record only, not a research-result report.

- `pytest`: 5 tests passed.
- Smoke configuration: `N=50`, `K=2`, `q=3`, `m={1,2,4,8}`, 2 graph trials,
  5 sampled sources per graph, 2 Union-Potential flow IDs.
- The smoke runner completed and the summarizer produced graph-trial-level
  confidence-interval tables.
- Route integrity counters in the smoke run were zero for loops, non-progress,
  potential-bound violations, physical-edge membership failures, and failure
  to reach the destination.

The implementation environment used Python 3.13.5 and NetworkX 3.6.1. The
previous Experiment 2 manifest records Python 3.14.7 and NetworkX 3.7. Because
the random-regular graph generator can produce different seeded samples across
NetworkX versions, the smoke data are not claimed as exact replays of the
previous Experiment 2 topology samples. The Experiment 2B runner records a
version warning and the full run should be executed in the user's previous
NetworkX 3.7 environment for exact replay.

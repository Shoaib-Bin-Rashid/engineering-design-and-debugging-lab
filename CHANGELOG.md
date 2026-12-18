# Changelog — `engineering-design-and-debugging-lab`

## [1.1.0] — 2026-12-18

### Added
- **14-Topic Differential-Tested DSA Interview Oracle (`src/debuglabs/dsa_oracle.py` + `tests/test_dsa_oracle.py`):** Optimal implementations paired with independent brute-force reference oracles and deterministic seeded fuzz tests across all 14 core algorithmic domains (Arrays/Strings, Hash Maps, Two Pointers, Sliding Window, Binary Search, Stack/Queue, Linked List, Trees, Graphs, Dynamic Programming, Greedy, Heap, Recursion/D&C, Backtracking).
- **7-Point Spoken Interview Explanation Guide (`dsa-oracle/SPOKEN_EXPLANATIONS_7POINT.md`).**
- Expanded verified pytest suite from **46 -> 60 passed (0 failed)** in `0.69s`.

## [1.0.0] — 2026-12-18

## Engineering Design & Debugging Lab v1.0.0

Initial stable release combining 12 architecture design specs with 15 executable debugging and root-cause postmortem labs.

### Verified Highlights
- **12 System Design ADRs** (`system-design/01..12`) each containing Mermaid architecture diagrams, concrete SLO/capacity numbers, API/data contracts, failure-mode mitigation tables, and security invariants
- **15 Executable Python Debugging Labs** (`src/debuglabs/labs.py` + `debugging/POSTMORTEMS.md`) empirically proving every `buggy` reproducer triggers the documented defect and every `fixed` implementation resolves it cleanly
- **`46/46` pytest checks passing** in `0.55s` (peak RSS `19.92 MB`, GitHub Actions CI green across Python 3.11 & 3.13).

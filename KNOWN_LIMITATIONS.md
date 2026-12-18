# Known Limitations — Engineering Design & Debugging Lab

1. **Single-Host Deterministic Reproducers:** Concurrency and timing labs (`dbg_11`, `dbg_07`, `dbg_15`) are scoped to deterministic single-machine reproduction so CI stays fast and flake-free.
2. **Design Specs Are Blueprints:** The 12 system design ADRs document reference architectures and trade-offs rather than live deployed multi-region cloud infrastructure.

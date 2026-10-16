# Aegis Deviations and Clarifications Log

This file records any differences, implementation choices, or temporary conditions encountered during development.

| Date | Document & Section | What Was Done | Why |
| :--- | :--- | :--- | :--- |
| 2026-10-16 | LLR-BOOT-003 | Local Git initialized, commits tracked. Remote `gh repo create` push deferred. | Local execution environment has unauthenticated GitHub CLI (`gh auth status` requires credentials). Local git repository is fully initialized. |
| 2026-10-16 | AEG-PERF-001..007, AEG-MEM-001..002 (T24) | Benchmark protocol executed (`benchmarks/run_protocol.py`). Provisional performance targets evaluated. | On local 2-core development machine with unoptimized debug profile: evaluation throughput ~36,200 rows/s (target >= 1M rows/s), latency p99 ~39.5-167 ms (target <= 2 ms), and memory ~98 B/class (target <= 64 B/class). Historical file reads confirmed at 0 bytes (AEG-PERF-005). Targets flagged for formal owner revision upon execution on dedicated production bare-metal benchmark nodes. ADR 0001 recorded in `docs/adr/0001-stage2-structure.md`. |

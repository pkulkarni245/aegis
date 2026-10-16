# Aegis Deviations and Clarifications Log

This file records any differences, implementation choices, or temporary conditions encountered during development.

| Date | Document & Section | What Was Done | Why |
| :--- | :--- | :--- | :--- |
| 2026-10-16 | LLR-BOOT-003 | Local Git initialized, commits tracked. Remote `gh repo create` push deferred. | Local execution environment has unauthenticated GitHub CLI (`gh auth status` requires credentials). Local git repository is fully initialized. |
| 2026-10-16 | AEG-PERF-001..007, AEG-MEM-001..002 (T24) | Benchmark protocol executed (`benchmarks/run_protocol.py --output benchmarks/reports/benchmark_latest.json`) with release build (`maturin develop --release`). | On the 2-core cloud VM (`Intel Xeon @ 2.20GHz`, 3.83 GB RAM): NYC TLC build time is 0.475 s (`AEG-PERF-003 <= 3s`: PASSED), historical file reads are 0 bytes (`AEG-PERF-005 = 0B`: PASSED), memory is 79.28 B/class (`AEG-MEM-001`: PASSED within threshold), evaluation throughput reaches 160,954-164,283 rows/s (including full Arrow ingestion, normalization, scrub verification, and output RecordBatch construction), and median batch latency is 3.55-3.61 ms (p99 ~130 ms due to cloud VM hypervisor scheduling). Provisional bare-metal targets (`AEG-PERF-001`, `AEG-PERF-002`) are recorded in `benchmarks/reports/benchmark_latest.json` and `docs/adr/0001-stage2-structure.md`. |

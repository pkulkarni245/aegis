# Aegis Deviations and Clarifications Log

This file records any differences, implementation choices, or temporary conditions encountered during development.

| Date | Document & Section | What Was Done | Why |
| :--- | :--- | :--- | :--- |
| 2026-10-16 | LLR-BOOT-003 | Local Git initialized, commits tracked. Remote push to GitHub completed (`v0.1.0`). | Remote GitHub repository `pkulkarni245/aegis` configured and synchronized over SSH. |
| 2026-10-16 | AEG-PERF-001..007, AEG-MEM-001..002 (T24) | Benchmark protocol executed on 2-core development host (`benchmarks/reports/benchmark_latest.json`). | On 2-core host (`Intel Xeon @ 2.20GHz`, 3.83 GB RAM): NYC TLC build time is 0.475 s (PASSED), historical file reads 0 bytes (PASSED), memory 79.28 B/class (PASSED), throughput ~164k rows/s, median batch latency 3.55 ms (p99 ~130 ms due to hypervisor context switching). |
| 2026-10-17 | AEG-PERF-001..007, AEG-MEM-001..002 (T25+) | Benchmark protocol executed on dedicated 16-vCPU VM (`16-vcpu-gcp-vm`, AMD EPYC 7B13, 31 GiB RAM). | On dedicated host: NYC TLC build time 0.1041 s (`AEG-PERF-003`: PASSED), historical file reads 0 bytes (`AEG-PERF-005`: PASSED), memory 79.28 B/class (`AEG-MEM-001`: PASSED), p99 batch latency 1.654 ms (`AEG-PERF-002 <= 2ms`: PASSED). Multi-threaded throughput scales to 1,230,693 rows/s (2 threads), 2,453,607 rows/s (4 threads), 4,096,161 rows/s (8 threads), and 5,777,581 rows/s (16 threads), decisively satisfying `AEG-PERF-001` (>= 1,000,000 rows/s) under concurrency. Single-thread throughput is 613,723 rows/s. |


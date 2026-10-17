# Changelog

All notable changes to Aegis will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-10-16

### Added
- Repository bootstrap, Rust workspace (`aegis-core`, `aegis-py`), and CI/nightly/benchmark workflows (Task T00).
- Policy model, JSON Schema draft 2020-12 (`schemas/aegis-policy.schema.json`), Rust semantic validator, SHA-256 policy hash, and schema signature (Task T01).
- Plain-Python reference oracle (`tests/reference_model.py`) and Hypothesis strategies (`tests/strategies.py`) (Task T02).
- Value representation (`Value`, `OrderedF64`) and Arrow column ingestion with coercions (Task T03).
- Unicode normalization (NFC/NFKC, default case folding, whitespace collapse, zero-padding) (Task T04).
- Opt-in generalization functions (integer bins, explicit edges, date/timestamp truncation, string prefix, value map) and write-through output representation (Task T05).
- Direct identifier scrub verification (SSN, email, phone, Luhn credit card, custom regex, token format validation) (Task T06).
- Per-QI sequential dictionaries, batch-local provisional codes, `ClassKey`, and HMAC-SHA256 class IDs (Task T07).
- Stage 2 adaptive prefix trie (`Trie`), $O(1)$ capacity-based memory accounting, memory ceiling saturation, and packed-key hash map benchmark baseline (Task T08).
- `ENTITY` subject model bookkeeping (`EntityBookkeeper`) with 128-bit `xxh3` token hashing (Task T09).
- Streaming Stage 2 builder, ascending-cardinality level ordering, baseline report generation, and change replay (Task T10).
- Stage 1 spatial void gate: 16-bit order-preserving quantization, Morton (Z-order) encoding up to 3 dimensions, augmented 1D interval index, exact bounding-box refine step, and incremental box extension (Task T11).
- Normative gate decision procedure (Steps A-G), small/large batch execution paths, `ALL_OR_NOTHING` transaction mode, degraded mode, consistency cross-check, and output `RecordBatch` builders (Task T12).
- PyO3 zero-copy Arrow bindings (`aegis._core`) with GIL release and strict `.pyi` type stubs (Task T13).
- `StorageAdapter` contract (`aegis.adapters.base`), `MemoryAdapter`, and adapter conformance test suite (Task T14).
- `AegisGate` orchestration (`SHADOW` and `ENFORCE` modes, commit lock, conflict retry, `AdmissionResult`, Hypothesis stateful differential test harness) (Task T15).
- `DuckDBAdapter` with `pragma_storage_info` Stage 1 bounds extraction, Morton-clustered writes, `SAME_SCHEMA` and `SEPARATE_SCHEMA` quarantine layouts, and enforcement point reporting (Task T16).
- Durable `.aegissnap` snapshot format, background snapshotter thread, startup recovery, and degraded-mode background rebuild (Task T17).
- Encrypted `.aegisspool` emergency spool (AES-256-GCM), capacity enforcement, and idempotent drain (Task T18).
- Quarantine index, background `QuarantineReconciler`, idempotent two-step release, and policy re-evaluation (Task T19).
- Automated table profiler (`aegis.profiler`): schema catalog, reservoir sampling, column classifier, greedy NMI clique cover, quarantine-rate estimator, and one-step coarsening suggestions (Task T20).
- Command-line interface (`aegis.cli.main`) covering all 12 P0 subcommands with `--json` output and exit codes (Task T21).
- Atomic metrics and Prometheus collector (`aegis.metrics`) plus structured `key=value` logging (`aegis.logging`) with zero data leakage (Task T22).
- 16-thread concurrency stress and step-by-step commit fault injection test suite (Task T23).
- Benchmark protocol runner (`benchmarks/run_protocol.py`), Criterion benchmark suites (`stage1`, `stage2`, `gate`), ADR 0001 (`docs/adr/0001-stage2-structure.md`), and published report (`benchmarks/reports/benchmark_latest.json`) (Task T24).
- Threat model (`docs/threat-model.md`), architecture guide (`docs/architecture.md`), operations manual (`docs/operations.md`), and end-to-end DuckDB streaming gate example (`examples/duckdb_streaming_gate.py`) (Task T25).

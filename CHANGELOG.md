# Changelog

All notable changes to Aegis will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.0] - 2026-11-27

### Added
- **Encrypted Raw-QI Vault (`_aegis_raw_vault`)**: Opt-in AES-256-GCM envelope encryption for quarantined rows (`crates/aegis-core/src/vault.rs`) using HKDF-derived time-window DEKs, 256-byte uniform padding, row-bound AAD, and atomic shred-on-release across `MemoryAdapter`, `DuckDBAdapter`, and `DeltaAdapter`.
- **Inline $(k, \ell)$-Diversity (`l_diversity`)**: Optional Stage 2 leaf frequency sketches computing Shannon entropy $\exp(H(S)) \ge \ell$ with `WARN` or `ENFORCE` (`BELOW_L`) modes.
- **Policy Transition Checker & Dual-Mode Migrator (`aegis.migration`)**: `check_policy_transition`, `PURE_COARSENING` atomic table rewrites, `BOUNDARY_SHIFT` `_aegis_policy_epoch` cutovers with automatic `ENTITY` epoch token re-keying, and `aegis policy check-transition` / `aegis policy migrate` CLI commands.
- **CAS Policy Replica Coordination (`StalePolicyEpochError`)**: Storage metadata fence automatically reloads sibling gate replicas on policy migration.
- **$k$-Suppressed Operational Aggregates (`aegis inspect --aggregates`)**: Privacy-safe dwell-time histograms, near-$k$ deficit histograms, `aegis_quarantine_oldest_age_seconds`, and `aegis_policy_epoch` Prometheus gauges.

### Fixed
- Hardened `load_or_create_persistent_audit_key` (`require_persistent_audit_key`) and ledger public-key pinning (`AEGIS_LEDGER_PUBLIC_KEY_PIN`).
- Hardened `reevaluate_quarantine` to preserve original `_aegis_quarantined_at` timestamps on still-quarantined rows, retry `CommitConflictError`, log signed `REEVALUATE` ledger entries, and notify `Reconciler`.
- Fail-closed `ProfilerError` propagation, keyed HMAC quarantine Merkle leaves, streamed `DeltaAdapter.open_snapshot()`, Spark driver Stage-2 count lookup, and dynamic `aegis.__version__` commit metadata.

## [0.2.0] - 2026-10-19

### Added
- **Delta Lake Adapter (Task T30)**: `DeltaAdapter` (`aegis.adapters.delta`) with ACID transaction guarantees, change data feed hydration, and partition pruning.
- **Change Feed Hydrator (Task T31)**: `Hydrator` (`aegis.hydrator`) streaming asynchronous Delta and storage change feeds into `AegisGate`.
- **Retractions and Erosion Monitoring (Task T32)**: `retract()` and `undo_retract()` operations, real-time class erosion detection, and `aegis_erosion_events_total` Prometheus alerting (`aegis.erosion`).
- **Storage and Index Verification (Task T33)**: `aegis verify-index` CLI subcommand and verification engine (`aegis.verifier`) ensuring bit-for-bit equivalence between storage and SpatialTrie.
- **Cryptographic Audit Ledger (Task T34)**: Append-only HMAC-SHA256 audit ledger (`aegis.ledger`) recording all gate decisions, policy digests, and commit watermarks (`aegis ledger verify`).
- **At-Rest AES-256-GCM Encryption (Task T35)**: Cryptographic protection for snapshots (`.aegissnap`) and quarantine stores using `AEGIS_AUDIT_KEY` and `AEGIS_SPOOL_KEY`.
- **Iceberg REST Catalog Proxy (Task T36)**: Real-time proxy server (`aegis proxy serve`, `aegis.proxy`) intercepting `CommitTableRequest`, evaluating Parquet data files against privacy invariants, and rejecting sub-$k$ commits with HTTP 400.
- **Oracle Thin Adapter & Mode M5 Monitor (Task T37)**: `OracleAdapter` (`aegis.adapters.oracle`) and Mode M5 operational monitor (`aegis monitor`, `aegis.monitor`) for non-invasive shadow risk profiling.
- **Soak Test Suite (Task T38)**: Long-run stability runner (`benchmarks/soak_test.py`, `tests/test_soak.py`) testing continuous ingestion, process restarts, fault injection, and RSS heap growth.
- **Mode M4 C ABI Library (Task T40)**: `aegis-c` crate, C headers (`include/aegis.h`), shared/static libraries (`libaegis.so`, `libaegis.a`), and C ABI test harness (`tests/test_c_abi.c`).
- **Oracle Callout Spike Report**: Feasibility assessment of Oracle 19c extproc and 21c/23c MLE integration paths (`docs/m4-oracle-callout-spike.md`).
- **Distributed PySpark Helper (Task T41)**: Driver-side partition accumulator and merge helper for distributed Spark engines (`aegis.distributed.spark`).
- **Advanced Adversary Mitigations (Task T42)**: Provenance diversity (`AEG-ADV-003`), burst detection (`AEG-ADV-004`), reconciler enforcement (`AEG-ADV-005`), and network response-time floors (`AEG-ADV-006`).
- **Coalescing Window ADR (Task T43)**: Decision record selecting durable spooling over in-memory windows (`docs/adr/0003-coalescing-window-evaluation.md`).
- **Datacenter Benchmark and Soak Validation**: 16-vCPU AMD EPYC 7B13 performance verification yielding 5.78M rows/s multi-threaded throughput, 0.104s NYC TLC build time, 1.65 ms p99 latency, and a 5,000,000-row soak run with 0% memory leaks (`docs/soak-test-report.md`, `docs/benchmark-comparison.md`).
- **Containerization and Microservice Orchestration**: Multi-stage `Dockerfile`, `docker-compose.yml`, sample policy, and continuous daemon modes for `aegis quarantine drain` and `aegis monitor`.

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

# Aegis Benchmark Protocol

This directory contains the benchmark protocol runner for Aegis (Specification Section 10.4 and Implementation Requirements Section 16.1 Task T24).

## Contents

- `run_protocol.py`: Executes the end-to-end benchmark protocol across the synthetic Zipfian, synthetic Uniform, UCI Adult, UCI Diabetes, and NYC TLC Taxi datasets, comparing the Stage 2 prefix trie against DuckDB full-scan, DuckDB materialized lookup, the packed-key hash map baseline (`AEG-IDX-005`), and Stage 2 with Stage 1 disabled (`AEG-PERF-007`).
- `reports/benchmark_latest.json`: Latest published JSON benchmark report containing hardware metadata, per-dataset build times, throughput, latency percentiles (`p50`, `p90`, `p99`), memory model breakdowns (Specification Section 7.2), batch-size sweeps, thread-scaling sweeps, and provisional target assessments.

## Running the Python Benchmark Protocol

Ensure the native extension is compiled with release optimizations before running benchmarks:

```bash
maturin develop --release
```

Run the full benchmark protocol and write the JSON report:

```bash
python benchmarks/run_protocol.py --output benchmarks/reports/benchmark_latest.json
```

Run the shortened quick verification mode (used by automated tests):

```bash
python benchmarks/run_protocol.py --quick --output /tmp/benchmark_quick.json
```

Or invoke via the Aegis CLI:

```bash
aegis benchmark --quick --output /tmp/benchmark_cli.json
```

## Running the Rust Criterion Microbenchmarks

`crates/aegis-core/benches/` provides three Criterion benchmark suites:

- `stage1`: Morton encoding (`2D` and `3D`), 16-bit order-preserving quantization, and Stage 1 spatial interval index queries (hit and void paths).
- `stage2`: Stage 2 adaptive prefix trie (`Trie`) vs packed-key hash map baseline (`HashedBaseline`) lookup and insert microbenchmarks (`LLR-TRIE-008`, `AEG-IDX-005`).
- `gate`: End-to-end `Engine::evaluate` microbenchmarks across small-batch (`ExecutionPath::Small`, 100 rows) and large-batch (`ExecutionPath::Large`, 1,000 rows) execution paths (`LLR-GATE-005`).

Run all Rust Criterion benchmarks:

```bash
cargo bench --workspace
```

Verify all Criterion benchmarks in fast test mode:

```bash
cargo bench --workspace -- --test
```

## Architecture Decision Record

See `docs/adr/0001-stage2-structure.md` for the empirical evaluation and architectural rationale comparing the Stage 2 prefix trie against the packed-key hash map baseline (`AEG-IDX-005`).

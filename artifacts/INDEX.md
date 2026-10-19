# Aegis Central Artifacts Manifest

This directory (`/home/pavan/aegis/artifacts/`) contains the centrally collected documentation, architectural decisions, operational playbooks, benchmarks, spike reports, and example code for Aegis.

## Artifact Catalog and Checksums

| File | Source Repository Path | Description | SHA-256 Checksum |
| :--- | :--- | :--- | :--- |
| `README.md` | `README.md` | Core project summary, architectural overview, quick start guide, container deployment, SDK usage, and verification commands. | `45783abcb93a936614af2f7bc5d32a2d111b1a878b1663858610d1ee61cdc866` |
| `CHANGELOG.md` | `CHANGELOG.md` | Version history documenting releases `v0.1.0` and `v0.2.0` (Tasks T00 through T43). | `610fc3810bd175a05b419c86e2077f5ac699ec42ffcad356ec1d39e56eb790c1` |
| `architecture.md` | `docs/architecture.md` | System architecture, dual-index design, normative write path (Steps A-I), reconciler, snapshotter, and spooler. | `03008d57062b4d0ee31477ce7682569fd19cbacd7b1cac243542a6782bb85576` |
| `threat-model.md` | `docs/threat-model.md` | Assets, adversaries (ADV-1..5), preconditions (PC-1..7), correctness invariants (I1..4), and known limits. | `98bb32a3e27d99098665945046d384dc1aff68df16c090eefd052c1228bcc441` |
| `operations.md` | `docs/operations.md` | Mandatory Caller Contract, key management (spool/audit), encrypted spool format, CLI playbooks, and alerts. | `31c638be00d11c0d1bae3fe7206cd1a003949d51cf0083003d7076d27c8c6a04` |
| `adr-0001-stage2-structure.md` | `docs/adr/0001-stage2-structure.md` | Architectural Decision Record on Stage 2 prefix trie vs packed-key hash map baseline (AEG-IDX-005). | `8c6c6b24cb3c971274241e5c8466a017740636913d8ab8e3847cfb2de38e19bb` |
| `adr-0003-coalescing-window-evaluation.md` | `docs/adr/0003-coalescing-window-evaluation.md` | Architectural Decision Record evaluating in-memory coalescing window vs durable spooling (AEG-CON-007). | `fef9de600e6d646b2afae8f17dcae78d6230beb2b4d0af25a85233a595a30c8c` |
| `m4-oracle-callout-spike.md` | `docs/m4-oracle-callout-spike.md` | Feasibility spike report evaluating Oracle 19c extproc and 21c/23c MLE architectures for Mode M4 C ABI callouts. | `fd187bc1ef220f31e9ed24f45a8e7af95ecb76ae1fd2335679a3acbed142a049` |
| `deviations.md` | `docs/deviations.md` | Deviations and clarifications log detailing local environment notes and benchmark target measurements. | `b87ed64d48a16c5de41ffaba8e79258b31d59a0fb9037fc325b2738b08b7633d` |
| `benchmark_latest.json` | `benchmarks/reports/benchmark_latest.json` | Published protocol results across 5 datasets, memory models, batch/thread sweeps, and target assessments. | `9d614ac630a14827e70d33a56e6c47c5d97c29be72458893304841a494908b78` |
| `benchmark_server_fresh.json` | `benchmarks/reports/benchmark_server_fresh.json` | Fresh verification benchmark results captured on 16-vCPU AMD EPYC 7B13 server instance (`trialvm`). | `961bb6164677fdbea44592cdd14292a7c692c8750ef0cda3c635f929d9f0cb51` |
| `benchmark-comparison.md` | `docs/benchmark-comparison.md` | Cross-specification benchmark comparison (2-vCPU dev host vs 16-vCPU dedicated AMD EPYC server). | `af4a7089fb9237cdd1757959de8212fce6b3b3414d477a35a470368e6f30e569` |
| `soak-test-report.md` | `docs/soak-test-report.md` | Extended 5,000,000-row soak and stability report with 199 crash restarts, 499 storage faults, and spool recovery. | `222957bf450daef30b2c11ac7729aaa2a0a20c647a9aa087737c7ce8b2372025` |
| `soak_test_server.json` | `benchmarks/reports/soak_test_server.json` | Machine-readable telemetry and verification metrics from the 50,000-iteration server soak test. | `e99e3c5c25408799a5257f292873c6cbcf8c32ad2a5b5fafb140b86cd6fedb0d` |
| `run_protocol.py` | `benchmarks/run_protocol.py` | Standalone benchmark protocol runner (AEG-PERF-001..007, AEG-MEM-001..002). | `32c9128742e5141dc5af0c6cacd84e793e8b4db8d8caa87375a01098519d795d` |
| `duckdb_streaming_gate.py` | `examples/duckdb_streaming_gate.py` | End-to-end streaming ingestion, quarantine, background reconciliation, and DuckDB storage verification. | `ae0f3d0c9b64460abbce29aecab0b80e0f101b5f50a7be5b1328884c1b5c05b1` |
| `docker-compose.yml` | `docker-compose.yml` | Microservice stack orchestration for Iceberg proxy, M5 monitor, Prometheus, and reconciler. | `8dde41e89f916bc7bf814fe8c85689e3af2899c21512b84495f9c823cd24a30b` |
| `production_services_demo.py` | `examples/production_services_demo.py` | End-to-end automated demonstration of Iceberg REST proxy, Prometheus metrics scraping, and M5 monitor. | `619095183054f0b91c8a107e14e3d08a97d8bb27a89c6898d5763d0fdf7866e0` |

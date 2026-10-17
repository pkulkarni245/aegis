# Aegis Central Artifacts Manifest

This directory (`/home/pavan/aegis/artifacts/`) contains the centrally collected documentation, architectural decisions, operational playbooks, benchmarks, spike reports, and example code for Aegis.

## Artifact Catalog and Checksums

| File | Source Repository Path | Description | SHA-256 Checksum |
| :--- | :--- | :--- | :--- |
| `README.md` | `README.md` | Core project summary, architectural overview, quick start guide, SDK usage, and verification commands. | `ddf400f18256f99251110c744aa48a19d7d7fc964dad69fe4690de0f41fd5b1e` |
| `CHANGELOG.md` | `CHANGELOG.md` | Version history documenting tasks T00 through T25 for release `v0.1.0`. | `8f8084bda7428897a95a67dcb25865fbca1cf02fe1035ca405d205ef21fbaddb` |
| `architecture.md` | `docs/architecture.md` | System architecture, dual-index design, normative write path (Steps A-I), reconciler, snapshotter, and spooler. | `03008d57062b4d0ee31477ce7682569fd19cbacd7b1cac243542a6782bb85576` |
| `threat-model.md` | `docs/threat-model.md` | Assets, adversaries (ADV-1..5), preconditions (PC-1..7), correctness invariants (I1..4), and known limits. | `98bb32a3e27d99098665945046d384dc1aff68df16c090eefd052c1228bcc441` |
| `operations.md` | `docs/operations.md` | Mandatory Caller Contract, key management (spool/audit), encrypted spool format, CLI playbooks, and alerts. | `31c638be00d11c0d1bae3fe7206cd1a003949d51cf0083003d7076d27c8c6a04` |
| `adr-0001-stage2-structure.md` | `docs/adr/0001-stage2-structure.md` | Architectural Decision Record on Stage 2 prefix trie vs packed-key hash map baseline (AEG-IDX-005). | `8c6c6b24cb3c971274241e5c8466a017740636913d8ab8e3847cfb2de38e19bb` |
| `adr-0003-coalescing-window-evaluation.md` | `docs/adr/0003-coalescing-window-evaluation.md` | Architectural Decision Record evaluating in-memory coalescing window vs durable spooling (AEG-CON-007). | `fef9de600e6d646b2afae8f17dcae78d6230beb2b4d0af25a85233a595a30c8c` |
| `m4-oracle-callout-spike.md` | `docs/m4-oracle-callout-spike.md` | Feasibility spike report evaluating Oracle 19c extproc and 21c/23c MLE architectures for Mode M4 C ABI callouts. | `fd187bc1ef220f31e9ed24f45a8e7af95ecb76ae1fd2335679a3acbed142a049` |
| `deviations.md` | `docs/deviations.md` | Deviations and clarifications log detailing local environment notes and benchmark target measurements. | `b87ed64d48a16c5de41ffaba8e79258b31d59a0fb9037fc325b2738b08b7633d` |
| `benchmark_latest.json` | `benchmarks/reports/benchmark_latest.json` | Published protocol results across 5 datasets, memory models, batch/thread sweeps, and target assessments. | `9d614ac630a14827e70d33a56e6c47c5d97c29be72458893304841a494908b78` |
| `benchmark-comparison.md` | `docs/benchmark-comparison.md` | Cross-specification benchmark comparison (2-vCPU dev host vs 16-vCPU dedicated AMD EPYC server). | `69f703e6316b73b689e44218acbe0710e145e7cb83ae2adb40d12394477210b8` |
| `run_protocol.py` | `benchmarks/run_protocol.py` | Standalone benchmark protocol runner (AEG-PERF-001..007, AEG-MEM-001..002). | `32c9128742e5141dc5af0c6cacd84e793e8b4db8d8caa87375a01098519d795d` |
| `duckdb_streaming_gate.py` | `examples/duckdb_streaming_gate.py` | End-to-end streaming ingestion, quarantine, background reconciliation, and DuckDB storage verification. | `ae0f3d0c9b64460abbce29aecab0b80e0f101b5f50a7be5b1328884c1b5c05b1` |

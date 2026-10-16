# Aegis

Aegis is a real-time admission gate and continuous k-anonymity enforcement engine preventing privacy drift in data lakehouses, warehouses, and event-driven data platforms.

## Architecture

Aegis operates in front of data storage, evaluating incoming batches against privacy policies:
- **Stage 1 (Spatial Void Gate)**: Multi-dimensional interval index based on Morton Z-order curve and spatial bounds to prove absence of matching records in storage with zero storage I/O.
- **Stage 2 (Prefix Trie)**: Compact, adaptive in-memory prefix trie maintaining exact equivalence class frequencies.
- **Quarantine and Reconciliation**: Asynchronous background reconciliation admitting rows once delayed cohorts reach k.

## Verification

To verify the build:
```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
maturin develop --release
ruff check python tests
ruff format --check python tests
mypy --strict python/aegis
pytest -q -m "not external and not slow"
```

## License

MIT (c) 2026 Pavan

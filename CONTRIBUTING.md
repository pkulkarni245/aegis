# Contributing to Aegis

## Operating Rules

1. **Source of Truth**: The requirements specification (`REQUIREMENTS_SPECIFICATION_v3.md`), then implementation requirements (`IMPLEMENTATION_REQUIREMENTS.md`), then code comments. Discrepancies must be recorded in `docs/deviations.md`.
2. **Order of Work**: Work through tasks in order. Each task finishes with full verification green.
3. **No Weakened Tests**: Never weaken, skip, or delete failing tests. Skips are allowed only for external services (`@pytest.mark.external`) or benchmarks (`@pytest.mark.slow`).
4. **No Placeholders**: Closed tasks must not contain `todo!()`, `unimplemented!()`, `pass`-only bodies, or unhandled exceptions.
5. **No Data Leakage in Logs**: Never log, print, or expose quasi-identifier values, identifier values, class keys, or row contents.
6. **Deterministic Randomness**: All randomness in tests must be seeded.

## Verification Commands

Every task must leave the following checks clean:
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

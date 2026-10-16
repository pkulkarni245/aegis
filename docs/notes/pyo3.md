# PyO3 Integration Notes

Probed against `pyo3` 0.30 and `pyo3-arrow` 0.20 on Python 3.11 / Rust 1.99.1.

## GIL Release API
In PyO3 0.30:
- Per LLR-PY-002, `Python::allow_threads` was renamed to `Python::detach` (`py.detach(move || { ... })`).
- Inside the closure, the Python GIL is detached/released, enabling parallel execution in Rust without holding the GIL.

## Arrow PyCapsule Integration
- `pyo3-arrow` 0.20 supports zero-copy Arrow data exchange via standard PyCapsule export/import protocol (`arrow-array` 59).
- Inputs can be accepted as `pyo3_arrow::PyRecordBatch` or PyCapsules without Python object conversions.

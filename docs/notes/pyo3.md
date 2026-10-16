# PyO3 Integration Notes

Probed against `pyo3` 0.30 and `pyo3-arrow` 0.20 on Python 3.11 / Rust 1.99.1.

## GIL Release API
In PyO3 0.30:
- GIL release is performed via `py.allow_threads(move || { ... })`.
- Inside the closure, the Python GIL is released, enabling multi-threaded evaluation in Rust.

## Arrow PyCapsule Integration
- `pyo3-arrow` 0.20 supports zero-copy Arrow data exchange via standard PyCapsule export/import protocol (`arrow-array` 59).
- Inputs can be accepted as `pyo3_arrow::PyRecordBatch` or PyCapsules without Python object conversions.

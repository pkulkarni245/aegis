# Aegis: Implementation Requirements (Low-Level)

| Field | Value |
| :--- | :--- |
| Document version | 1.0.0 |
| Parent specification | `REQUIREMENTS_SPECIFICATION_v3.md` version 3.0.0 (referred to as "the spec") |
| Audience | An agentic programmer (or engineer) implementing Aegis from scratch |
| Target repository | `aegis`, MIT License |
| Date | 2026-10-16 |

This document turns the spec into concrete build instructions: toolchain, repository layout, data structures, algorithms, file formats, interfaces, tests and an ordered task list. Low-level requirements have identifiers `LLR-<AREA>-<NNN>` and trace to spec requirements (`AEG-...`).

---

## 0. Operating Rules for the Implementer

These rules apply to every task. They are requirements, not suggestions.

| ID | Rule |
| :--- | :--- |
| LLR-OPS-001 | Source of truth: the spec, then this document, then code comments. If they disagree, do not choose silently. Record the discrepancy in `docs/deviations.md` (date, location in both documents, what you did, why) and raise it with the owner before closing the task. |
| LLR-OPS-002 | Work through the tasks of Section 16 in order. Do not start a task before the previous task's definition of done is met, unless the task list marks them as independent. |
| LLR-OPS-003 | Each task ends with: all verification commands of Section 1.4 passing, tests for the task's requirements written and passing, docs updated, one or more commits whose messages reference the task id (for example `T07: add prefix trie lookup and insert`). |
| LLR-OPS-004 | Never weaken, skip or delete a failing test to make a task pass. Tests that need external services (Oracle, MinIO, Iceberg REST) are gated by environment variables and the pytest marker `external`; they are the only allowed skips. No `#[ignore]` in Rust except for benchmarks-as-tests explicitly marked `slow`. |
| LLR-OPS-005 | No placeholders in closed tasks: no `todo!()`, `unimplemented!()`, `pass`-only bodies, or `raise NotImplementedError` on any code path the task covers. Optional adapter methods for capabilities the adapter does not have MUST raise `CapabilityNotSupportedError`, not `NotImplementedError`. |
| LLR-OPS-006 | Before relying on any external API whose exact behaviour matters (DuckDB `pragma_storage_info` output format, PyO3 GIL release API name, `deltalake` commit metadata parameter, `pyo3-arrow` types), write a small probe test against the installed version and record findings in `docs/notes/<topic>.md`. |
| LLR-OPS-007 | Ask the owner before: changing a public API defined here, adding a dependency not listed in Section 1, changing an on-disk format, or changing any default value listed in the spec. |
| LLR-OPS-008 | Style rules of spec Section 9 apply everywhere: no emojis, icons or decorative symbols; plain professional English; no filler words; comments explain why. |
| LLR-OPS-009 | Never log, print, or put in exception messages any QI value, identifier value, class key or row content. Use counts, column names, batch ids and reason codes. |
| LLR-OPS-010 | All randomness in tests is seeded. Hypothesis uses a fixed database directory in CI and a printed seed on failure. |
| LLR-OPS-011 | Keep functions small and named with standard database and statistics terms (spec Section 9.1). Public Rust items and public Python functions have doc comments. |

---

## 1. Toolchain and Dependencies

### 1.1 Toolchain
* Rust stable. Record the version used at bootstrap in `rust-toolchain.toml` (channel pinned to that version, components `rustfmt`, `clippy`).
* Python 3.10 or newer for development (CI matrix: 3.10, 3.12, 3.13).
* maturin 1.x as the build backend.
* `gh` CLI for repository creation (Task T00).

### 1.2 Rust Crates (P0)

| Crate | Used for |
| :--- | :--- |
| `arrow-array`, `arrow-schema`, `arrow-buffer`, `arrow-select`, `arrow-ipc`, `arrow-cast` | Arrow data structures, IPC for spool, casting |
| `pyo3` (feature `abi3-py310`, `extension-module` in `aegis-py` only) | Python bindings |
| `pyo3-arrow` | Arrow PyCapsule import and export (confirm compatibility with the chosen `pyo3` version per LLR-OPS-006) |
| `serde`, `serde_json` | Policy parsing (`deny_unknown_fields`), snapshot header |
| `bincode` (serde mode) | Snapshot body encoding |
| `hashbrown` with `ahash` | Hash maps |
| `smallvec` | Class keys |
| `parking_lot` | `RwLock`, `Mutex` |
| `thiserror` | Error enums |
| `tracing` | Structured logging in Rust |
| `sha2`, `hmac` | Policy hash, schema signature, body checksums, class ids |
| `aes-gcm`, `rand` (OsRng) | Spool encryption (P0), snapshot encryption (P1) |
| `base64` | Key decoding |
| `unicode-normalization`, `caseless` | NFC/NFKC and Unicode default case folding |
| `regex` | Scrub verification and token formats |
| `chrono` | Date arithmetic for truncation |
| `xxhash-rust` (feature `xxh3`) | 128-bit entity id hashing |
| Dev: `proptest`, `criterion`, `tempfile` | Property tests, benchmarks, temp dirs |

### 1.3 Python Packages

| Phase | Packages |
| :--- | :--- |
| P0 runtime | `pyarrow>=15`, `duckdb>=1.1`, `PyYAML`, `jsonschema`, `prometheus_client` |
| P0 development | `maturin`, `pytest`, `pytest-timeout`, `hypothesis`, `ruff`, `mypy`, `numpy` (profiler statistics) |
| P1 | `deltalake`, `oracledb`, `fastapi`, `uvicorn`, `httpx`, `pyiceberg`, `testcontainers`, `boto3` |

### 1.4 Verification Commands
Every task MUST leave these green:

```
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace
maturin develop --release
ruff check python tests
ruff format --check python tests
mypy --strict python/aegis
pytest -q -m "not external and not slow"
```

---

## 2. Bootstrap (Task T00)

| ID | Requirement |
| :--- | :--- |
| LLR-BOOT-001 | Create the `aegis` repository directory, run `git init`, add `.gitignore` (Rust `target/`, Python caches, `.venv/`, `*.so`, `state/`, `spool/`, benchmark outputs). |
| LLR-BOOT-002 | `LICENSE`: MIT, copyright year 2026, holder taken from `git config user.name`. |
| LLR-BOOT-003 | Create the GitHub repository with `gh repo create aegis --private --source . --remote origin --push` (private until the owner decides otherwise, spec O1). |
| LLR-BOOT-004 | `pyproject.toml`: build backend `maturin`; `[tool.maturin] python-source = "python"`, `module-name = "aegis._core"`, `manifest-path = "crates/aegis-py/Cargo.toml"`, features `pyo3/extension-module`. Distribution name `aegis` for local use (PyPI name to be decided before publishing). Console script `aegis = "aegis.cli.main:main"`. |
| LLR-BOOT-005 | GitHub Actions workflow `ci.yml` running Section 1.4 on Linux x86_64 for Python 3.10 and 3.13; `nightly.yml` for the large differential run; `bench.yml` (manual and weekly). |
| LLR-BOOT-006 | `CONTRIBUTING.md` summarising Section 0 rules and Section 1.4 commands. `CHANGELOG.md` with an Unreleased section. |

---

## 3. Repository Layout

```
aegis/
├── Cargo.toml                         # workspace: crates/aegis-core, crates/aegis-py (aegis-ffi-c in P2)
├── pyproject.toml
├── rust-toolchain.toml
├── README.md  LICENSE  CHANGELOG.md  CONTRIBUTING.md
├── schemas/
│   └── aegis-policy.schema.json       # JSON Schema draft 2020-12 (Section 13)
├── crates/
│   ├── aegis-core/
│   │   ├── Cargo.toml
│   │   ├── benches/
│   │   │   ├── stage2.rs              # trie vs packed-key hash map baseline
│   │   │   ├── stage1.rs
│   │   │   └── gate.rs
│   │   └── src/
│   │       ├── lib.rs                 # #![forbid(unsafe_code)]; module exports
│   │       ├── error.rs               # CoreError (Section 14)
│   │       ├── policy.rs              # Policy structs, validation, policy hash, schema signature
│   │       ├── value.rs               # Value, QiType, ordering keys
│   │       ├── ingest.rs              # Arrow column -> Vec<Value> with coercions
│   │       ├── normalize.rs           # normalization rules
│   │       ├── generalize.rs          # opt-in generalization functions
│   │       ├── identifiers.rs         # identifier form checks, scrub verification
│   │       ├── dictionary.rs          # per-QI dictionaries, provisional codes
│   │       ├── class_key.rs           # ClassKey, canonical bytes, class id HMAC
│   │       ├── stage2/
│   │       │   ├── mod.rs             # Trie API
│   │       │   ├── node.rs            # adaptive nodes
│   │       │   ├── entity.rs          # ENTITY bookkeeping
│   │       │   ├── build.rs           # streaming build
│   │       │   └── hashed_baseline.rs # packed-key hash map, benchmarks only (cfg feature "bench-baseline")
│   │       ├── stage1/
│   │       │   ├── mod.rs             # Stage1 API, availability state
│   │       │   ├── quantize.rs        # order-preserving 16-bit quantization
│   │       │   ├── morton.rs          # interleave for up to 3 dims
│   │       │   ├── interval_index.rs  # sorted intervals with prefix max end
│   │       │   └── bounds.rs          # bounds table parsing, coverage check
│   │       ├── gate.rs                # decision procedure, EvaluationPlan
│   │       ├── output.rs              # build admitted/quarantined RecordBatches (write-through, audit columns)
│   │       ├── engine.rs              # Engine: owns state, locks, degraded mode, apply
│   │       ├── reconcile.rs           # quarantine index, release candidates
│   │       ├── snapshot.rs            # format, durability protocol
│   │       ├── spool.rs               # encrypted Arrow IPC spool
│   │       ├── memory.rs              # memory accounting helpers
│   │       └── metrics.rs             # atomic counters, histogram buckets
│   └── aegis-py/
│       ├── Cargo.toml
│       └── src/lib.rs                 # PyO3 module aegis._core (Section 11)
├── python/aegis/
│   ├── __init__.py                    # public API, __all__
│   ├── py.typed
│   ├── _core.pyi                      # type stubs for the native module
│   ├── policy.py                      # load JSON/YAML, JSON Schema validation, hand to Engine
│   ├── gate.py                        # AegisGate orchestration (Section 9)
│   ├── models.py                      # AdmissionResult and enums
│   ├── exceptions.py
│   ├── keys.py                        # key loading from environment
│   ├── metrics.py                     # prometheus_client bridge
│   ├── logging_setup.py               # log format of spec Section 9.2
│   ├── reconciler.py                  # release orchestration
│   ├── snapshotter.py                 # background snapshot thread
│   ├── profiler/
│   │   ├── __init__.py
│   │   ├── catalog.py
│   │   ├── sample.py
│   │   ├── classify.py
│   │   ├── cliques.py                 # NMI clique cover (Section 8.6)
│   │   └── report.py                  # quarantine-rate estimates, coarsening suggestions
│   ├── adapters/
│   │   ├── __init__.py
│   │   ├── base.py                    # StorageAdapter contract (Section 10.1)
│   │   ├── memory_adapter.py
│   │   └── duckdb_adapter.py
│   └── cli/
│       ├── __init__.py
│       └── main.py
├── docs/
│   ├── architecture.md  threat-model.md  operations.md  deviations.md
│   ├── adr/0001-stage2-structure.md
│   └── notes/
├── examples/
│   └── duckdb_streaming_gate.py
├── benchmarks/
│   ├── README.md
│   └── run_protocol.py
└── tests/
    ├── conftest.py
    ├── reference_model.py
    ├── strategies.py                  # Hypothesis strategies
    ├── fixtures/                      # policies, small datasets
    ├── test_policy.py
    ├── test_identifiers.py
    ├── test_normalize.py
    ├── test_generalize.py
    ├── test_stage2.py
    ├── test_stage1.py
    ├── test_gate_scenarios.py         # spec Section 10.3 S1-S17
    ├── test_gate_differential.py
    ├── test_concurrency.py
    ├── test_snapshot_recovery.py
    ├── test_spool.py
    ├── test_reconciler.py
    ├── test_profiler.py
    ├── test_cli.py
    ├── test_metrics_logging.py
    └── adapters/
        ├── conformance.py
        ├── test_memory.py
        └── test_duckdb.py
```

---

## 4. Core Data Model (Rust)

### 4.1 Values and Types

```rust
/// Declared QI type in the policy.
pub enum QiType { String, Integer, Float, Decimal, Date, Timestamp, Boolean }

/// A normalized (and possibly generalized) QI value.
/// Null is represented out of band and can never equal a string such as "<NULL>".
#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i64),
    /// f64 stored as its total-order bit pattern (f64::total_cmp semantics); NaN never stored.
    Float(OrderedF64),
    /// Decimal as (unscaled i128, scale) normalized to the policy scale.
    Decimal(i128, u8),
    /// Days since 1970-01-01.
    Date(i32),
    /// Microseconds since epoch, UTC.
    Timestamp(i64),
    Str(Box<str>),
}
```

| ID | Requirement |
| :--- | :--- |
| LLR-VAL-001 | `Value::Null` is the only representation of missing data. Ingest maps Arrow nulls, `NaN`, and strings that are empty after normalization to `Null` (AEG-NRM-004, -009). Float `-0.0` is normalized to `+0.0` so signed zeros do not split equivalence classes. |
| LLR-VAL-002 | Infinite floats produce row reason `INVALID_VALUE`; they never become a `Value`. |
| LLR-VAL-003 | Every Stage-1-eligible value has an ordering key: `Int`, `Date`, `Timestamp`, `Bool` map to `i64`; `Float` and `Decimal` map to `f64` (Decimal converted with its scale). String values have no ordering key (AEG-SPA-002). |

### 4.2 Arrow Ingestion and Coercion

| Declared type | Accepted Arrow types | Coercion |
| :--- | :--- | :--- |
| String | Utf8, LargeUtf8, Utf8View, Dictionary(Int*, Utf8) | none |
| Integer | Int8-Int64, UInt8-UInt32; Utf8 | Utf8 parsed with `i64::from_str` after trim; failure gives `INVALID_VALUE`. UInt64 values above `i64::MAX` give `INVALID_VALUE`. |
| Float | Float32, Float64; Int*; Utf8 | Utf8 parsed as f64 |
| Decimal | Decimal128 | rescaled to policy scale; precision loss gives `INVALID_VALUE` |
| Date | Date32, Date64, Timestamp(any unit, any tz); Utf8 (`YYYY-MM-DD`) | Timestamps converted to UTC date |
| Timestamp | Timestamp(any unit, any tz) | converted to UTC microseconds |
| Boolean | Boolean; Utf8 (`true`/`false`, case-insensitive) | |

| ID | Requirement |
| :--- | :--- |
| LLR-ING-001 | Any other Arrow type for a QI column raises `SchemaMismatchError` (batch refused). |
| LLR-ING-002 | Ingestion reads Arrow buffers directly; it MUST NOT round-trip through Python objects (AEG-GATE-002). |

### 4.3 Policy Structures
`policy.rs` mirrors the JSON Schema of Section 13 with `#[serde(deny_unknown_fields)]`.

| ID | Requirement |
| :--- | :--- |
| LLR-POL-001 | Semantic validation runs after parsing and returns all errors at once (a list), each naming the JSON path. Rules: `k >= 2`; every table column classified exactly once (QI, identifier, operational, sensitive), except that a column declared in `identifiers` with `form: MASKED` and `masked_handling: QUASI_IDENTIFIER` MUST also appear in `quasi_identifiers`; `entity_key` rules of AEG-POL-003; identifier rules of AEG-PII-002/003; `ENFORCE` requires `status: approved` and approval fields; M5 integration requires `SHADOW`; cliques reference only Stage-1-eligible QIs, have 1-3 members, and cover every eligible QI; generalization parameters are well-formed (width > 0, edges strictly increasing, top-code above bottom-code). |
| LLR-POL-002 | Policy hash: SHA-256 over the canonical JSON serialization (keys sorted, no insignificant whitespace, UTF-8). Exposed as lowercase hex. |
| LLR-POL-003 | Schema signature (class-key fingerprint, AEG-SCH-003): SHA-256 over canonical JSON of `[subject_model, entity_key, [ {column, type, normalize, generalize} for each QI in policy order ]]`. Changing `k`, mode, Stage 1 settings, identifiers (other than `entity_key`) or quarantine settings MUST NOT change the signature. |
| LLR-POL-004 | Python `Policy.load(path)` reads JSON or YAML, validates against `schemas/aegis-policy.schema.json` with `jsonschema`, then passes the JSON string to the Rust `Engine`, which re-validates semantically. A parity test runs every fixture in `tests/fixtures/policies/{valid,invalid}` through both validators and requires the same accept or reject outcome. |

### 4.4 Dictionaries and Class Keys

| ID | Requirement |
| :--- | :--- |
| LLR-DICT-001 | One `Dictionary` per QI: `map: HashMap<Value, u32>`, `values: Vec<Value>`. Code 0 is reserved for `Value::Null` in every dictionary. Codes are assigned in insertion order and never reused or reassigned while the trie lives. |
| LLR-DICT-002 | During evaluation, a value missing from the dictionary gets a provisional code from a batch-local table, starting at `0x8000_0000` and unique per distinct value within the batch. Provisional codes never enter the trie. Two different novel values always get different provisional codes (AEG-NRM-008). |
| LLR-DICT-003 | In `apply()` (Step I), novel values of admitted classes are inserted into the dictionary, and the plan's provisional codes are remapped to permanent codes before trie insertion. |
| LLR-KEY-001 | `ClassKey = SmallVec<[u32; 8]>` holding codes in **policy QI order**. The trie permutes to level order internally. |
| LLR-KEY-002 | Canonical class bytes (for class ids): schema signature (32 bytes) followed, for each QI in policy order, by a type tag byte and a length-prefixed (u32 LE) value encoding (`Null` = tag 0 with length 0). |
| LLR-KEY-003 | `class_id = lowercase_hex(HMAC-SHA256(audit_key, canonical_class_bytes))[0..32]`. The audit key is 32 bytes from `AEGIS_AUDIT_KEY` (base64). In `ENFORCE`, a missing key refuses startup. In `SHADOW`, a random per-process key is generated and a warning logged. |

### 4.5 Stage 2: Prefix Trie Layout

```rust
pub struct Trie {
    level_order: Vec<usize>,        // level -> policy QI index, ascending distinct count at build
    nodes: Vec<Node>,               // arena; NodeId = u32 index
    leaf_counts: Vec<u32>,          // LeafId = u32 index; count per class (rows or distinct entities)
    root: u32,
    classes: u64,                   // leaves with count > 0
    watermark: Watermark,           // storage version the counts correspond to
    last_decrement_version: Option<Watermark>,
}

pub enum Node {
    /// Sorted keys, children aligned by index. Used while fanout <= 32.
    Small { keys: Vec<u32>, children: Vec<u32> },
    /// Fanout > 32.
    Large { map: HashMap<u32, u32> },
}
```

| ID | Requirement |
| :--- | :--- |
| LLR-TRIE-001 | Depth equals d. Nodes at levels 0..d-2 have children that are `NodeId`s; nodes at level d-1 have children that are `LeafId`s indexing `leaf_counts`. |
| LLR-TRIE-002 | `Small` nodes are searched by binary search. A `Small` node converts to `Large` when inserting its 33rd key. P0 does not convert back. |
| LLR-TRIE-003 | `lookup(key) -> u32` returns 0 when any edge is missing; it never allocates. |
| LLR-TRIE-004 | `insert_or_add(key, delta)` creates missing nodes and the leaf, then adds `delta` to the leaf count. `subtract(key, delta)` (P1) saturates at zero and leaves zero-count leaves in place (compaction happens on rebuild). |
| LLR-TRIE-005 | `prefix_count(prefix)` sums leaf counts under the prefix by traversal. For `ENTITY` the result is the sum of per-class distinct counts (an upper bound of distinct entities in the prefix). It is used only for reports and MUST NOT be used in admission decisions. |
| LLR-TRIE-006 | `memory_bytes()` sums capacity-based sizes of all vectors and maps (Vec capacity times element size, hash map bucket count times entry size plus control bytes), dictionaries and entity maps. Tested against a counting global allocator within 10% (AEG-IDX-006). |
| LLR-TRIE-007 | Memory ceiling: before inserting new nodes or leaves, compare `memory_bytes()` plus the estimated growth with `max_memory_mb`. If exceeded, set `saturated = true`, skip insertion of new paths, and return the affected class keys to the caller so the gate spools them (AEG-IDX-007). |
| LLR-TRIE-008 | The packed-key hash map baseline (`hashed_baseline.rs`) packs codes into `u128` when every code fits the bit budget, otherwise falls back to `Box<[u32]>`. It exists only behind the cargo feature `bench-baseline` and in `benches/stage2.rs`. |

### 4.6 ENTITY Bookkeeping

| ID | Requirement |
| :--- | :--- |
| LLR-ENT-001 | `entity_id = xxh3_128(token UTF-8 bytes)` as `u128`. |
| LLR-ENT-002 | `pairs: HashMap<(u128, u32 /*LeafId*/), u32 /*row count*/>`. The leaf count of a class equals the number of pairs with that LeafId and a row count above zero. |
| LLR-ENT-003 | Insert of a row for entity e in class t: increment `pairs[(e, leaf_t)]`. If it went from 0 to 1, increment `leaf_counts[leaf_t]`. Delete (P1) is the mirror image. |
| LLR-ENT-004 | Evaluation of class t in a batch: `batch_entities(t)` = distinct entity ids among the class's candidate rows. Short-circuit if `|batch_entities(t)| >= k`. Otherwise `new_entities(t)` = those without a pair `(e, leaf_t)` (a class absent from the trie has no pairs), and the class is admitted if `leaf_counts[leaf_t] + |new_entities(t)| >= k`. |
| LLR-ENT-005 | A null `entity_key` value in an `ENTITY` table quarantines the row with reason `MISSING_ANCHOR` (the entity key is an implicit anchor). |

### 4.7 Watermarks
`Watermark` is an opaque string supplied by the adapter, plus a monotonic `u64` sequence assigned by the engine on each `apply`, so ordering does not depend on string comparison. Snapshots store both.

---

## 5. Normalization and Generalization

### 5.1 Normalization (AEG-NRM-001..004)

| ID | Requirement |
| :--- | :--- |
| LLR-NRM-001 | String pipeline, in this order: Unicode NFC (or NFKC when `normalize.unicode = "nfkc"`); trim Unicode whitespace at both ends; collapse internal whitespace runs to one ASCII space if `normalize.collapse_whitespace = true`; Unicode default case folding (`caseless::default_case_fold_str`) if `normalize.case = "fold"`; zero-padding if `normalize.zero_pad = n`; empty result becomes `Null`. |
| LLR-NRM-002 | Zero-padding applies only when the value consists of ASCII digits after the previous steps. Otherwise the row gets `INVALID_VALUE`. Values longer than n digits are left unchanged. Integer-typed input to a string QI with `zero_pad` (for example ZIP stored as an integer) is formatted as decimal digits first. |
| LLR-NRM-003 | Default `case`: `fold` for string QIs unless `normalize.case = "preserve"` is declared. The profiler proposes `preserve` for columns whose name matches code patterns (`*_code`, `icd*`, `cpt*`). |
| LLR-NRM-004 | Normalization MUST be idempotent: `normalize(normalize(x)) == normalize(x)`. A proptest asserts this for every rule combination (the reconciler relies on it when re-reading quarantined values). |

### 5.2 Generalization (AEG-NRM-005, -006)
All functions are applied after normalization, only when the QI declares a `generalize` block.

| Function | Policy syntax | Result |
| :--- | :--- | :--- |
| Integer bins | `{"bin_width": w, "origin": o}` | `o + floor((v - o) / w) * w` (floor division on i64; overflow gives `OUT_OF_DOMAIN`) |
| Explicit edges | `{"edges": [e0, e1, ...]}` (strictly increasing) | largest `e_i <= v`; `v < e0` gives bottom-code if declared, else `OUT_OF_DOMAIN` |
| Float bins | `{"bin_width": w, "origin": o}` on Float | same formula in f64 |
| Rounding | `{"round_decimals": n}` | round half to even at n decimals |
| Top-coding | `{"top_code": {"at": T}}` | `v >= T` gives `T` |
| Bottom-coding | `{"bottom_code": {"at": B}}` | `v <= B` gives `B` |
| Date truncation | `{"truncate": "month" \| "quarter" \| "year"}` | first day of the period |
| Timestamp truncation | `{"truncate": "hour" \| "day" \| "month" \| "year"}` | start of the period, UTC |
| String prefix | `{"prefix": n}` | first n Unicode scalar values |
| Value map | `{"value_map": {...}, "unmapped": "OUT_OF_DOMAIN" \| "keep"}` | mapped value; keys matched after normalization |

| ID | Requirement |
| :--- | :--- |
| LLR-GEN-001 | Top- and bottom-coding are applied before binning; the coded value is then binned like any other value only if it is not itself the code value. Simplest correct order: if `v >= T` return `T`; if `v <= B` return `B`; else bin. |
| LLR-GEN-002 | Generalization MUST be idempotent: `g(g(x)) == g(x)` for every function. Proptest required. |
| LLR-GEN-003 | Output values keep the declared type (spec AEG-NRM-006). The output builder casts back to the input column's Arrow type where lossless (for example Int32 stays Int32 when the binned value fits); otherwise it uses the declared type's canonical Arrow type (Int64, Float64, Date32, Timestamp(us, UTC), Utf8). |
| LLR-GEN-004 | Null passes through generalization unchanged. |

---

## 6. Identifier Checks (AEG-PII)

| ID | Requirement |
| :--- | :--- |
| LLR-PII-001 | `REMOVED`: the batch either lacks the column or the column's null count equals its length. Otherwise refuse with check name `removed_not_null`. Output batches never contain `REMOVED` columns. |
| LLR-PII-002 | `KEYED_TOKEN` format check: `format.regex` compiled with `^(?:...)$` anchoring added by Aegis; or `format.prefix` + `format.length` (total length in characters) + `format.alphabet` in `hex` (lowercase), `HEX` (uppercase), `base32`, `base64url`, `alnum`. Non-null values failing the check count toward `format_mismatch`. |
| LLR-PII-003 | Raw-pattern checks (default set, applied to `KEYED_TOKEN` and `MASKED` columns unless `raw_patterns` overrides). `ssn`: after removing `-` and spaces, exactly 9 ASCII digits. `email`: matches `^[^@\s]+@[^@\s]+\.[^@\s]+$`. `phone`: after removing spaces, `(`, `)`, `-`, `.` and one leading `+`, 10 to 15 ASCII digits. `card`: after removing spaces and `-`, 13 to 19 ASCII digits passing the Luhn checksum. Each check reports its own count (`raw_pattern:ssn` and so on). |
| LLR-PII-004 | `raw_patterns` accepts `"default"`, a list of names from the default set plus custom `{name, regex}` entries, or `"none"` with a required `justification`. |
| LLR-PII-005 | Checks run on every non-null value of every row, vectorized over the Arrow string buffers (iterate offsets and bytes; no per-value allocation for the digit checks). |
| LLR-PII-006 | Any non-zero count refuses the batch with `ScrubVerificationError { column, check, count }`. The engine returns the first failing column and check in policy order, and the error lists all failing `(column, check, count)` triples. No output batch is produced. |
| LLR-PII-007 | In `SHADOW` mode the checks still run and are reported in metrics, but never refuse a batch, and in mode M5 they do not run at all. |

---

## 7. Stage 2 Build and Maintenance

| ID | Requirement |
| :--- | :--- |
| LLR-BLD-001 | Build is single-pass over `adapter.open_snapshot(columns)` where columns are the QIs plus `entity_key` if any. For each record batch: ingest, normalize, generalize, encode with permanent dictionary codes, and aggregate into a temporary map: `HashMap<ClassKey, u32>` for `EVENT` or `HashMap<(ClassKey, u128), u32>` for `ENTITY`. Rows that would be refused or quarantined during evaluation (invalid values) are counted in the baseline report and skipped. |
| LLR-BLD-002 | After the pass, compute level order by ascending dictionary size (ties broken by policy order), then insert every aggregated class into the trie in level order. Free the temporary map. |
| LLR-BLD-003 | Peak memory during build is bounded by the temporary map plus the trie plus one record batch. The adapter reader uses batches of at most 65,536 rows. |
| LLR-BLD-004 | The baseline report (AEG-PER-006) is a JSON file in `state_dir/reports/baseline-<watermark>.json`: number of classes, classes below k, rows in classes below k, rows skipped by reason, level order (column names), build seconds. File mode 0600. |
| LLR-BLD-005 | Change replay (`apply_changes`) consumes `ChangeSet`s in watermark order. Inserted rows go through the same path as Step I. Deleted rows (P1) go through `subtract`. Each ChangeSet advances the watermark. |

---

## 8. Stage 1 Algorithms

### 8.1 Bounds Input
Adapters return `Stage1Bounds { watermark: str, table: pa.Table, coverage_ok: bool }`. The table has one row per file or row group ("unit"):

| Column | Type | Meaning |
| :--- | :--- | :--- |
| `unit_id` | utf8 | Stable identifier of the file or row group |
| `row_count` | int64, nullable | Rows in the unit, if known |
| `<qi>__min`, `<qi>__max` | the QI's Arrow type, nullable | Bounds for each Stage-1-eligible QI; null means unbounded on that side |

| ID | Requirement |
| :--- | :--- |
| LLR-S1-001 | If `coverage_ok` is false, Stage 1 is unavailable for that watermark (metric and `stage1 inspect` show why). |
| LLR-S1-002 | Bounds are used only when their watermark sequence equals the engine's current sequence. Otherwise Stage 1 is stale and skipped (no fast path, no cross-check, not usable in degraded mode). |
| LLR-S1-003 | **Incremental extension.** After each `apply`, the engine appends a synthetic unit `aegis:<seq>` whose bounds are the per-column min and max of the evaluated values of the admitted rows, and stamps the bounds with the new watermark. This keeps bounds over-covering (PC-7) without reading storage. Change replay does the same for hydrated inserts. |
| LLR-S1-004 | **Full refresh.** The gate replaces the bounds from `adapter.stage1_bounds()` periodically (default every 60 s or every 100 commits, whichever comes first) and at startup. A refresh whose watermark is older than the engine's current watermark is extended with synthetic units for all commits since that watermark, from the engine's in-memory commit log of per-commit boxes (kept since the last full refresh), before use. |

### 8.2 Quantization (LLR-S1-01x)

| ID | Requirement |
| :--- | :--- |
| LLR-S1-010 | When loading bounds from `adapter.stage1_bounds()`, the engine transforms bounds for each dimension by applying normalization and generalization: `min' = g(min)`, `max' = g(max)` (null bounds remain null). This ensures over-coverage on pre-existing baseline tables without requiring historical data rewrites. Per clique dimension, compute `lo` and `hi` as the minimum of all unit minimums and maximum of all unit maximums (ignoring nulls) using the ordering keys of LLR-VAL-003. If every unit is unbounded on a side, use the type's full range for that side. |
| LLR-S1-011 | `q(v) = 0` if `hi == lo`; otherwise `floor((v - lo) / (hi - lo) * 65535)` clamped to `[0, 65535]`, computed in `i128` for integer keys and `f64` for float keys. `q` is monotone non-decreasing. A null unit bound maps to 0 (min) or 65535 (max). |
| LLR-S1-012 | Quantization parameters are recomputed whenever bounds change; all unit intervals are rebuilt (O(M log M)). |

### 8.3 Morton Encoding

| ID | Requirement |
| :--- | :--- |
| LLR-S1-020 | For a clique of c dimensions (c in 1..3) and 16-bit codes `x_0..x_{c-1}`: bit j of `x_i` goes to bit `c*j + i` of the result, for j in 0..16. Result fits in `u64` (at most 48 bits). Implement with a loop or bit tricks in safe Rust. |
| LLR-S1-021 | Unit interval: `[z(q(min_0), ..., q(min_{c-1})), z(q(max_0), ..., q(max_{c-1}))]`. |
| LLR-S1-022 | Proptest: for random boxes and random points inside them, `z(point)` lies inside the box interval (monotonicity); round trip `deinterleave(interleave(x)) == x`. |

### 8.4 Interval Index and Query

| ID | Requirement |
| :--- | :--- |
| LLR-S1-030 | Per clique, store arrays sorted by interval start: `starts: Vec<u64>`, `ends: Vec<u64>`, `unit: Vec<u32>`, and `max_end: Vec<u64>` where `max_end[i] = max(ends[0..=i])`. |
| LLR-S1-031 | Query for point code z: if `starts.is_empty()` or `z < starts[0]`, return an empty candidate set (proven void); otherwise `idx` = last position with `starts[idx] <= z` (binary search); scan `i = idx, idx-1, ...` while `max_end[i] >= z`; every `i` with `ends[i] >= z` is a candidate unit. |
| LLR-S1-032 | Refine: a candidate unit contains the point if, for every clique dimension, `min' <= v <= max'` on the exact ordering keys of the generalized bounds (null bound = unbounded). The clique proves void if no candidate contains the point. |
| LLR-S1-033 | A class whose value is `Null` in any dimension of a clique is not evaluated on that clique (no proof). |
| LLR-S1-034 | A class is proven `c_hist = 0` if any clique proves void. |
| LLR-S1-035 | The engine records per clique: evaluated, proven-void, candidates scanned (for the knockout ratio metric and benchmark reports). |

### 8.5 Roles in the Gate

| ID | Requirement |
| :--- | :--- |
| LLR-S1-040 | Fast path: evaluate Stage 1 only for classes below k after the short-circuit. A proven zero skips the trie lookup unless the class is selected for cross-check. |
| LLR-S1-041 | Cross-check selection is deterministic: select the class if `xxh3_64(batch_id || canonical_class_bytes) / 2^64 < rate` (`always` means rate 1.0, `off` means 0). Selected classes are also looked up in the trie; a non-zero count raises the inconsistency path of spec Section 4.5. |
| LLR-S1-042 | Degraded mode: as spec AEG-SPA-007(b). Rows of unresolved classes get `SPOOLED / DEGRADED_MODE`. |

### 8.6 Clique Cover (Profiler, AEG-SPA-003)

| ID | Requirement |
| :--- | :--- |
| LLR-CLQ-001 | Inputs: the profiling sample restricted to Stage-1-eligible QIs. Discretize each column into up to 32 equal-frequency bins (nulls form their own bin). Compute entropies `H_i` and mutual information `I_ij` from bin counts; `NMI_ij = 2 I_ij / (H_i + H_j)`, or 0 when `H_i + H_j = 0`. |
| LLR-CLQ-002 | Greedy cover: while some eligible QI is uncovered, choose the pair (i, j) with the highest NMI among pairs containing at least one uncovered QI (ties: lower policy index first). Then add a third QI m maximizing `min(NMI_mi, NMI_mj)` if that value is at least 0.1, preferring uncovered QIs. Mark members covered. If exactly one eligible QI remains uncovered and no pair exists, it forms a single-member clique. If there is only one eligible QI, it is a single-member clique. |
| LLR-CLQ-003 | Output cliques are written to the draft policy in policy order of their first member. Deterministic for a given sample and seed. |

---

## 9. Gate, Engine and Orchestration

### 9.1 Evaluation (Rust, `gate.rs`)
`Engine::evaluate(batch: RecordBatch, batch_id: &str, opts: EvalOptions) -> Result<EvaluationPlan, CoreError>` performs spec Section 4.5 Steps A to G:

```
A  check schema: every QI and the entity_key present; every column classified
   (unknown column: ENFORCE -> UnclassifiedColumn error; SHADOW -> note in plan)
   identifier checks (Section 6) -> ScrubVerification error on failure
B  ingest + normalize each QI column -> per-row Value or row reason
   null anchor or null entity_key -> MISSING_ANCHOR
C  row filters (P2; none in P0)
D  generalize -> per-row Value or OUT_OF_DOMAIN
E  take the engine read lock (held until the end of F)
   encode values to codes (permanent or provisional), aggregate rows by ClassKey
   collect entity ids per class (ENTITY)
F  per class, in deterministic order (sorted by ClassKey):
     1 short-circuit
     2 Stage 1 (if available and fresh)
     3 Stage 2 lookup (if not degraded); degraded -> SPOOLED/DEGRADED_MODE
     memory check: classes needing new trie paths beyond the ceiling -> SPOOLED/MEMORY_PRESSURE
   ALL_OR_NOTHING handling
G  fixpoint helper `recompute(plan, classes)` available for the commit-conflict path
build outputs (output.rs) and release the lock
```

| ID | Requirement |
| :--- | :--- |
| LLR-GATE-001 | Row reasons are assigned at the first step that fails, with precedence: `INVALID_VALUE`, `MISSING_ANCHOR`, `OUT_OF_DOMAIN`, then class-level reasons. |
| LLR-GATE-002 | `EvaluationPlan` fields: `batch_id`, `policy_hash`, `base_seq`, `base_watermark`, `row_verdict: Vec<u8>`, `row_reason: Vec<u8>` (0 = none), `admitted: Option<RecordBatch>`, `quarantined: Option<RecordBatch>`, `spooled: Option<RecordBatch>` (original input rows, for the spool), `deltas: Vec<ClassDelta>` (class key with provisional codes, novel values, row count, `entity_counts: SmallVec<[(u128, u32); 4]>` tracking each distinct entity and its admitted row count in this batch), `quarantine_deltas` (BELOW_K classes and their rows and entities), `counts` by verdict and reason, `stage_stats` (short-circuit, Stage 1 evaluated and void, Stage 2 lookups, cross-checks), `elapsed_seconds`. |
| LLR-GATE-003 | Output batches (`output.rs`): `admitted` contains the input columns minus `REMOVED` identifier columns, with QI columns replaced by evaluated values (LLR-GEN-003) in `ENFORCE`, or original values in `SHADOW`; plus `_aegis_batch_id` when the adapter requests it (`EvalOptions.batch_id_column`). `quarantined` contains the same columns plus the `AUGMENTED` audit columns of AEG-QUA-002 (`_aegis_row_id` = `<batch_id>:<row index>`; `_aegis_state` = `QUARANTINED`); the adapter converts to `JSON_BLOB` layout when configured. |
| LLR-GATE-004 | In `SHADOW`, `admitted` contains every row that is not refused, verdicts are still computed and counted, `quarantined` is empty, and deltas cover all written rows (so the trie mirrors storage). |
| LLR-GATE-005 | A small-batch path (no hash aggregation; sort rows by class key and scan runs) and a large-batch path (hash aggregation) MUST both exist behind `EvalOptions.path = Auto | Small | Large`. `Auto` switches at `gate.small_batch_max_rows` (default 256, to be set from benchmark). The differential test runs both. |

### 9.2 Apply and Concurrency (Rust, `engine.rs`)

| ID | Requirement |
| :--- | :--- |
| LLR-ENG-001 | Engine state lives behind one `parking_lot::RwLock<State>` (dictionaries, trie, entity pairs, quarantine index, Stage 1, watermark, sequence). `evaluate` holds the read lock for Steps E-F only. `apply`, `apply_changes`, `set_stage1_bounds`, `quarantine_load` and `write_snapshot` serialization take the write lock (snapshot serialization takes the read lock). |
| LLR-ENG-002 | `validate_plan(plan)` returns `NeedsReevaluation` if any decrement was applied after `plan.base_seq` (P1). In P0 it checks only that the policy hash matches. |
| LLR-ENG-003 | `apply(plan, new_watermark)`: insert novel values into dictionaries; remap provisional codes; insert or add trie counts and entity pairs; add quarantine deltas to the quarantine index; remove released rows from the quarantine index; increment sequence; set watermark; extend Stage 1 bounds (LLR-S1-003); update counters used by the snapshot trigger; return the list of class ids whose release condition may now hold (classes touched by this plan that have quarantined rows). |
| LLR-ENG-004 | In degraded mode, `apply` updates only the sequence, watermark and Stage 1 extension; trie and entity updates are skipped because the rebuild plus change replay will include these commits. |
| LLR-ENG-005 | `enter_degraded(reason)` and `leave_degraded()` are explicit. Rebuild runs on a Python background thread calling `build_begin`, `build_feed`, `build_finish`, then `apply_changes` from the build watermark until caught up, then `leave_degraded`. |
| LLR-ENG-006 | All public engine methods release the GIL in the binding layer (Section 11). |

### 9.3 Orchestration (Python, `gate.py`)

```python
class AegisGate:
    def __init__(self, policy: Policy, adapter: StorageAdapter, state_dir: str | os.PathLike,
                 *, spool_dir: str | os.PathLike | None = None) -> None: ...
    def open(self) -> None: ...                      # recovery (Section 12.3), bounds load, threads start
    def admit(self, batch: "pa.RecordBatch | pa.Table | ArrowStreamExportable",
              batch_id: str) -> AdmissionResult: ...
    def close(self) -> None: ...                     # stop threads, final snapshot
    def get_metrics(self) -> dict[str, float]: ...
    def __enter__(self) -> "AegisGate": ...
    def __exit__(self, *exc: object) -> None: ...
```

`admit` algorithm:

```
validate batch_id (non-empty, <= 200 chars, [A-Za-z0-9._:#-])
plan = engine.evaluate(batch, batch_id, opts)          # GIL released; may raise batch refusals
spool plan.spooled rows (if any) as batch "<batch_id>#spool"
with self._commit_lock:
    engine.validate_plan(plan)
    expected_watermark = plan.base_watermark
    for attempt in 1..3:
        try:
            result = adapter.commit(plan.admitted, plan.quarantined, batch_id,
                                    expected_watermark=expected_watermark, metadata=...)
            break
        except CommitConflictError:
            hydrate: for cs in adapter.stream_changes(engine.watermark(), cols): engine.apply_changes(cs)
            if hydrated changes contained deletions:
                plan = engine.evaluate(batch, batch_id, opts)
                spool plan.spooled rows (if any) as batch "<batch_id>#spool"
            expected_watermark = engine.watermark()
    else: spool whole batch with ENGINE_FAULT; return SPOOLED result
    candidates = engine.apply(plan, result.new_watermark)
if self._reconciler is not None: self._reconciler.notify(candidates)
if self._snapshotter is not None: self._snapshotter.notify(plan.counts.admitted)
metrics + log line
return AdmissionResult(...)
```

| ID | Requirement |
| :--- | :--- |
| LLR-ORC-001 | Any exception from the adapter other than `CommitConflictError` during commit spools the whole batch with `ENGINE_FAULT` and re-raises as `CommitFailedError` only if spooling also fails. If spooling succeeds, `admit` returns a result with verdict `SPOOLED`. |
| LLR-ORC-002 | Batch refusals (`SchemaMismatchError`, `UnclassifiedColumnError`, `ScrubVerificationError`, `BatchRejectedError`) propagate to the caller unchanged. Nothing is written or spooled. |
| LLR-ORC-003 | `admit` is thread-safe. Evaluation runs concurrently; commit and apply are serialized by `_commit_lock`, so apply order equals commit order. |
| LLR-ORC-004 | `close()` stops the reconciler and snapshotter threads, writes a final snapshot, and closes the adapter. The CLI host installs `SIGTERM` and `SIGINT` handlers that call `close()` (AEG-PER-002). |

### 9.4 Reconciler (`reconcile.rs`, `reconciler.py`)

| ID | Requirement |
| :--- | :--- |
| LLR-REC-001 | Quarantine index: `HashMap<ClassKey, QClass { rows: u32, entities: HashSet<u128>, row_ids: Vec<String> }>` for rows in state `QUARANTINED`, reason `BELOW_K`, active policy hash. Loaded at `open()` from `adapter.read_quarantined(...)` via `engine.quarantine_load(batch)`, which re-normalizes stored values (idempotent per LLR-NRM-004 and LLR-GEN-002). |
| LLR-REC-002 | Release condition: `EVENT`: `trie_count + rows >= k`. `ENTITY`: `trie_count + |entities without a pair in the class| >= k`. |
| LLR-REC-003 | The reconciler thread wakes on `notify(candidates)` and every `reconciler.period_seconds` (default 5). For each candidate class meeting the condition: read its rows with `adapter.read_quarantined(class_ids=[...])`, strip audit columns, call `gate` internals to evaluate with batch id `release-<first 24 hex of sha256(class_id + sorted row ids)>`, and commit with `released_row_ids` set to the rows admitted. The deterministic batch id makes a retried release idempotent (AEG-CON-005). |
| LLR-REC-004 | Release goes through the full decision procedure. If the release evaluation does not admit (for example because of a concurrent deletion), the rows stay quarantined. |

---

## 10. Storage Adapters

### 10.1 Contract (`adapters/base.py`)

```python
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator, Mapping, Optional, Sequence
import pyarrow as pa


@dataclass(frozen=True)
class Capabilities:
    atomic_multi_table: bool
    change_feed: bool
    stage1_bounds: bool
    deletes: bool
    permission_check: bool
    row_counts: bool
    batch_id_column: bool          # protected table carries _aegis_batch_id


@dataclass(frozen=True)
class ChangeSet:
    watermark: str
    inserted: Optional[pa.RecordBatch]
    deleted: Optional[pa.RecordBatch]
    foreign: bool


@dataclass(frozen=True)
class CommitResult:
    new_watermark: str
    admitted_rows: int
    quarantined_rows: int
    released_rows: int
    already_committed: bool        # batch_id seen before; nothing written this time


@dataclass(frozen=True)
class Stage1Bounds:
    watermark: str
    table: pa.Table
    coverage_ok: bool


@dataclass(frozen=True)
class QuarantineFilter:
    policy_hash: str
    state: str = "QUARANTINED"
    reason: Optional[str] = "BELOW_K"
    class_ids: Optional[Sequence[str]] = None
    limit: Optional[int] = None


class StorageAdapter(ABC):
    @abstractmethod
    def connect(self) -> None: ...
    @abstractmethod
    def close(self) -> None: ...
    def __enter__(self) -> "StorageAdapter":
        self.connect()
        return self
    def __exit__(self, *exc: object) -> None:
        self.close()

    @abstractmethod
    def capabilities(self) -> Capabilities: ...
    @abstractmethod
    def describe_schema(self) -> pa.Schema: ...
    @abstractmethod
    def sample(self, rows: int, seed: int) -> pa.Table: ...
    @abstractmethod
    def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]: ...
    @abstractmethod
    def current_watermark(self) -> str: ...
    @abstractmethod
    def commit(self, admitted: Optional[pa.RecordBatch], quarantined: Optional[pa.RecordBatch],
               batch_id: str, expected_watermark: str, metadata: Mapping[str, str],
               released_row_ids: Optional[Sequence[str]] = None) -> CommitResult: ...
    @abstractmethod
    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table: ...

    # Optional capabilities: raise CapabilityNotSupportedError when not supported.
    def stream_changes(self, since: str, columns: Sequence[str]) -> Iterator[ChangeSet]: ...
    def stage1_bounds(self, columns: Sequence[str]) -> Stage1Bounds: ...
    def delete(self, rows: pa.Table, batch_id: str) -> CommitResult: ...
    def read_new_rows(self, since_value: object, column: str) -> pa.Table: ...
    def check_enforcement(self) -> "EnforcementReport": ...
```

| ID | Requirement |
| :--- | :--- |
| LLR-ADP-001 | `commit` MUST be idempotent per `batch_id`: if the batch id was already committed, return `already_committed=True` with the stored watermark and write nothing (but still apply `released_row_ids` marking if it had not been applied). `admitted` and `quarantined` parameters MAY be `None` or contain 0 rows; adapters MUST skip insertions for empty inputs without raising errors. |
| LLR-ADP-002 | `commit` raises `CommitConflictError` when the storage version differs from `expected_watermark`. |
| LLR-ADP-003 | `open_snapshot` returns a reader whose rows all belong to the returned watermark (one read transaction or a version-pinned read). |
| LLR-ADP-004 | `tests/adapters/conformance.py` defines a parametrized test class that every adapter test module instantiates. It covers: idempotent commit, conflict detection, snapshot consistency under a concurrent commit, change feed completeness, quarantine round trip in both layouts, release marking, bounds coverage (when supported), and capability errors. |

### 10.2 MemoryAdapter (P0)
Holds the protected table, quarantine table and batch registry as Arrow tables in memory, with an integer version. Stage 1 bounds: one unit per committed batch (min and max of each requested column). All capabilities true except `permission_check`. Used by unit tests and the differential harness.

### 10.3 DuckDBAdapter (P0)

| ID | Requirement |
| :--- | :--- |
| LLR-DDB-001 | Constructor: `DuckDBAdapter(database: str, table: str, *, schema: str = "main", quarantine_schema: str = "aegis_quarantine", meta_schema: str = "aegis_meta", quarantine_mode: str = "AUGMENTED")`. |
| LLR-DDB-002 | `prepare()` (called by `aegis init`, never implicitly) creates `meta_schema.versions(table_name VARCHAR PRIMARY KEY, version BIGINT NOT NULL)`, `meta_schema.batches(table_name VARCHAR, batch_id VARCHAR, version BIGINT, admitted BIGINT, quarantined BIGINT, released BIGINT, committed_at TIMESTAMP, PRIMARY KEY (table_name, batch_id))`, the quarantine table, and adds `_aegis_batch_id VARCHAR` to the protected table if absent. |
| LLR-DDB-003 | `commit`: in one transaction (`BEGIN`, `COMMIT`, `ROLLBACK` on error): check the batches table for `batch_id`; read the version and compare with `expected_watermark`; if `admitted is not None and admitted.num_rows > 0`: register view and `INSERT INTO <t> BY NAME SELECT * FROM <view>`; if `quarantined is not None and quarantined.num_rows > 0`: register view and insert quarantine rows likewise; if `released_row_ids is not None and len(released_row_ids) > 0`: update released rows (`UPDATE ... SET _aegis_state = 'RELEASED', _aegis_released_at = now(), _aegis_release_batch_id = ? WHERE _aegis_row_id IN (...)`); increment the version; insert the batches row; commit; unregister any registered views. |
| LLR-DDB-004 | `open_snapshot`: a dedicated cursor runs `BEGIN TRANSACTION`, reads the version, then `SELECT <cols> FROM <t>` and returns `fetch_record_batch(65536)`; the transaction is committed when the reader is exhausted or closed (wrap the reader). |
| LLR-DDB-005 | `stream_changes(since)`: `SELECT <cols>, b.version FROM <t> JOIN meta.batches b ON <t>._aegis_batch_id = b.batch_id AND b.table_name = ? WHERE b.version > ? ORDER BY b.version`, yielding one ChangeSet per version. P0 has no deletions in DuckDB except through `retract()` (P1). |
| LLR-DDB-006 | `stage1_bounds`: first run the probe of LLR-OPS-006 and record the `pragma_storage_info` stats format of the installed DuckDB version in `docs/notes/duckdb-stats.md`. Then, in one transaction: read the version and `SELECT count(*) FROM <t>`, query `pragma_storage_info('<t>')` for the eligible columns, group segments by `row_group_id`, parse min and max for each column (unparsable means null, which is unbounded), compute each row group's row count from the segment counts of one column, and set `coverage_ok = (sum of row-group counts == count(*))`. If the probe shows that statistics are not available for data that has not been checkpointed, `coverage_ok` will be false until a checkpoint; record this in the notes and expose `stage1.checkpoint_every_commits` (default 0 = never) in the adapter options. |
| LLR-DDB-007 | Clustered writes (`stage1.cluster_writes`): before insert, sort admitted rows by the engine-provided Morton key over all eligible QIs (`engine.morton_sort_indices(batch)`). |
| LLR-DDB-008 | `JSON_BLOB` layout: `payload_json` built with DuckDB `to_json(struct_pack(...))` over the non-audit columns. |
| LLR-DDB-009 | Enforcement for DuckDB is process-level. `check_enforcement` reports `scope = "embedded"` and never fails. |

---

## 11. Python Binding API (`aegis._core`)

The binding exposes one class, `Engine`, plus a few module functions. `python/aegis/_core.pyi` MUST mirror it exactly.

```python
class Engine:
    def __init__(self, policy_json: str, *, audit_key: bytes | None, spool_key: bytes | None,
                 spool_key_id: str | None) -> None: ...
    # build and recovery
    def build_begin(self, watermark: str) -> None: ...
    def build_feed(self, batch: ArrowArrayExportable) -> None: ...
    def build_finish(self) -> dict[str, object]: ...           # baseline report fields
    def apply_changes(self, watermark: str, inserted: ArrowArrayExportable | None,
                      deleted: ArrowArrayExportable | None) -> None: ...
    def write_snapshot(self, path: str) -> dict[str, object]: ...  # header fields
    def load_snapshot(self, path: str) -> dict[str, object]: ...
    @staticmethod
    def read_snapshot_header(path: str) -> dict[str, object]: ...
    # stage 1
    def set_stage1_bounds(self, watermark: str, bounds: ArrowStreamExportable, coverage_ok: bool) -> None: ...
    def stage1_status(self) -> dict[str, object]: ...
    def morton_sort_indices(self, batch: ArrowArrayExportable) -> list[int]: ...
    # evaluation
    def evaluate(self, batch: ArrowArrayExportable | ArrowStreamExportable, batch_id: str, *,
                 batch_id_column: bool, path: str = "auto", release: bool = False) -> Plan: ...
    def validate_plan(self, plan: Plan) -> None: ...
    def apply(self, plan: Plan, new_watermark: str) -> list[str]: ...  # release candidate class ids
    # quarantine
    def quarantine_load(self, batch: ArrowStreamExportable) -> int: ...
    def release_ready(self, class_ids: list[str]) -> list[str]: ...
    # state
    def watermark(self) -> str: ...
    def sequence(self) -> int: ...
    def degraded(self) -> str | None: ...                      # reason or None
    def enter_degraded(self, reason: str) -> None: ...
    def leave_degraded(self) -> None: ...
    def metrics(self) -> dict[str, float]: ...
    def memory_bytes(self) -> int: ...
    def policy_hash(self) -> str: ...
    def schema_signature(self) -> str: ...
    # spool
    def spool_write(self, directory: str, batch: ArrowArrayExportable, batch_id: str, reason: str) -> str: ...
    def spool_read(self, path: str) -> tuple[dict[str, object], "pyarrow.Table"]: ...

class Plan:
    batch_id: str
    base_watermark: str
    verdict: str                                  # APPROVED | PARTIAL | QUARANTINED | SPOOLED
    row_verdicts: "pyarrow.Array"                 # dictionary<int8, utf8>
    row_reasons: "pyarrow.Array"
    admitted: "pyarrow.RecordBatch | None"
    quarantined: "pyarrow.RecordBatch | None"
    spooled: "pyarrow.RecordBatch | None"
    counts: dict[str, int]
    stage_stats: dict[str, int]
    elapsed_seconds: float

def validate_policy(policy_json: str) -> list[str]: ...       # semantic errors, empty if valid
def normalize_for_tests(policy_json: str, column: str, values: ArrowArrayExportable) -> "pyarrow.Array": ...
```

| ID | Requirement |
| :--- | :--- |
| LLR-PY-001 | Arrow inputs and outputs use the Arrow PyCapsule interface through `pyo3-arrow`; no Python-object iteration over rows. |
| LLR-PY-002 | Every method that does more than read a scalar releases the GIL (`Python::allow_threads`, or its renamed equivalent in the PyO3 version used; record which in `docs/notes/pyo3.md`). |
| LLR-PY-003 | Rust errors map to Python exceptions per Section 14. No Rust panic may cross the boundary; a panic is caught and converted to `EngineFaultError`. |
| LLR-PY-004 | `normalize_for_tests` exists only to let the reference model reuse production normalization (Section 17.1); it is not part of the public API and is excluded from `aegis.__all__`. |

---

## 12. Persistence Formats and Recovery

### 12.1 Snapshot File (AEG-PER-001..003)

```
offset  size  field
0       8     magic = b"AEGISSNP"
8       2     format_version (u16 LE) = 1
10      4     header_len (u32 LE)
14      H     header: UTF-8 JSON object
14+H    B     body: bincode (serde) encoding of SnapshotBody
```

Header JSON fields: `aegis_version`, `policy_hash`, `schema_signature`, `watermark`, `sequence`, `created_at` (RFC 3339 UTC), `level_order` (column names), `subject_model`, `classes`, `body_len`, `body_sha256` (hex), `body_encoding` = `"bincode-serde-1"`, `encrypted` (false in P0).

`SnapshotBody`: dictionaries, trie arena (nodes, leaf counts, root), entity pairs, quarantine index, watermark, sequence.

| ID | Requirement |
| :--- | :--- |
| LLR-SNP-001 | Write procedure: serialize under the read lock to an in-memory buffer; write preamble, header and body to `<path>.tmp` opened with mode 0600; `fsync` the file; `rename` to `<path>`; open the directory and `fsync` it. |
| LLR-SNP-002 | Read procedure: check magic and version (unknown version gives `SnapshotFormatError`); parse header; read exactly `body_len` bytes; verify `body_sha256` (mismatch gives `SnapshotCorruptError`); compare `schema_signature` with the active policy (mismatch gives `SnapshotPolicyMismatchError`); deserialize. |
| LLR-SNP-003 | Snapshot path: `state_dir/snapshots/<table>.aegissnap`. Only the latest snapshot is kept. |
| LLR-SNP-004 | The snapshotter thread (`snapshotter.py`) writes a snapshot when `interval_seconds` elapsed since the last one or `every_admitted_rows` were admitted, and on `close()`. Failures are logged and counted; they never stop admission. |

### 12.2 Spool File (AEG-FLT-002..005)

```
offset  size  field
0       8     magic = b"AEGISSPL"
8       2     format_version (u16 LE) = 1
10      4     header_len (u32 LE)
14      H     header: UTF-8 JSON {batch_id, policy_hash, reason, created_at, rows, key_id, nonce (base64)}
14+H    C     AES-256-GCM ciphertext of an Arrow IPC stream; associated data = bytes [0, 14+H)
```

| ID | Requirement |
| :--- | :--- |
| LLR-SPL-001 | File name: `<spool_dir>/<table>/<20-digit zero-padded sequence>-<batch_id with characters outside [A-Za-z0-9._-] replaced by _>.aegisspool`. Written with the snapshot durability procedure. |
| LLR-SPL-002 | Key: 32 bytes from `AEGIS_SPOOL_KEY` (base64), id from `AEGIS_SPOOL_KEY_ID`. Nonce: 12 random bytes from `OsRng` per file. Without a key, `ENFORCE` refuses to start; `SHADOW` never spools. |
| LLR-SPL-003 | Capacity: the gate tracks total spool bytes; when adding a file would exceed `limits.spool_max_mb`, raise `SpoolFullError` and write nothing. |
| LLR-SPL-004 | Ephemeral-path warning: warn at startup if the spool directory is on `tmpfs` (check `/proc/mounts`) or under `/tmp`. |
| LLR-SPL-005 | `aegis spool drain` processes files in sequence order: decrypt, re-evaluate through `AegisGate.admit` with the original batch id (idempotent), delete the file after a successful commit, `fsync` the directory. |

### 12.3 Recovery at `open()` (AEG-PER-004)

```
engine.enter_degraded("startup")
load Stage 1 bounds from the adapter (if supported); set them on the engine
if snapshot exists:
    try load_snapshot
    except SnapshotFormatError | SnapshotCorruptError | SnapshotPolicyMismatchError: log, go to rebuild
    if adapter supports change_feed: replay stream_changes(snapshot watermark) ; leave_degraded
    else if adapter.current_watermark() == snapshot watermark: leave_degraded
    else: go to rebuild
rebuild (background thread):
    watermark, reader = adapter.open_snapshot(columns)
    build_begin(watermark); build_feed(batch) for each batch; build_finish() -> baseline report
    replay stream_changes(watermark) until caught up (repeat until no new changes)
    leave_degraded
load quarantine index (read_quarantined) -> engine.quarantine_load
start reconciler and snapshotter threads
```

During degraded mode, `admit` keeps working per LLR-S1-042.

---

## 13. Policy JSON Schema (`schemas/aegis-policy.schema.json`)

JSON Schema draft 2020-12, `additionalProperties: false` at every object level. Properties:

| Property | Type and constraints |
| :--- | :--- |
| `policy_version` | string, semver pattern |
| `status` | enum `draft`, `approved` |
| `table` | object: `adapter` (enum `memory`, `duckdb`, `delta`, `iceberg`, `oracle`), `name` (string), optional `database`, `schema`, `uri` |
| `integration_mode` | enum `SDK`, `ICEBERG_PROXY`, `ORACLE_CLIENT`, `ORACLE_CALLOUT`, `MONITOR` |
| `mode` | enum `SHADOW`, `ENFORCE` |
| `enforcement` | object: `approved_by` (string or null), `approved_at` (date-time or null), `strict_enforcement` (boolean, default true) |
| `k` | integer, minimum 2 |
| `subject_model` | enum `ENTITY`, `EVENT` |
| `entity_key` | string (required when `ENTITY`) |
| `event_attestation` | object `attested_by`, `attested_at`, `reason` (required when `EVENT`) |
| `quasi_identifiers` | array (min 1) of objects: `column`, `type` (enum per Section 4.1), optional `normalize` (`case`, `unicode`, `collapse_whitespace`, `zero_pad`), optional `generalize` (exactly one function from Section 5.2 plus optional `top_code`, `bottom_code`), optional `decimal_scale` |
| `anchors` | array of QI column names |
| `identifiers` | array of objects: `column`, `form` (enum), and per form: `subject`, `format`, `tokenizer`, `key_custodian`, `attested_by`, `attested_at`, `raw_patterns`, `justification`, `masked_handling` |
| `operational_columns`, `sensitive_columns` | arrays of strings |
| `transaction_mode` | enum `ROW_LEVEL_SPLIT`, `ALL_OR_NOTHING` |
| `all_or_nothing_action` | enum `QUARANTINE`, `REJECT` |
| `quarantine` | object: `mode` (enum `AUGMENTED`, `JSON_BLOB`), `namespace`, `retention_days` (integer >= 1) |
| `deletion_consistency` | enum `STRICT`, `EVENTUAL`; optional `max_lag_seconds` |
| `stage1` | object: `enabled` (boolean), `cliques` (array of arrays of 1-3 strings), `cross_check` (`mode` enum `sampled`, `always`, `off`; `rate` number in (0, 1]), `cluster_writes` (boolean), `refresh_seconds`, `refresh_commits` |
| `limits` | object: `max_memory_mb` (integer >= 16), `spool_max_mb` (integer >= 1) |
| `snapshot` | object: `interval_seconds` (integer >= 1), `every_admitted_rows` (integer >= 1) |
| `reconciler` | object: `period_seconds` (number > 0) |
| `monitor` | object (M5 only): `watermark_column`, `poll_seconds` |

Conditional rules (`if`/`then`) encode: `entity_key` when `ENTITY`; `event_attestation` when `EVENT`; approval fields when `ENFORCE`; `MONITOR` requires `SHADOW`. Rules that JSON Schema cannot express (column cross-references, clique eligibility, generalization parameter consistency) are enforced by the Rust semantic validator (LLR-POL-001).

---

## 14. Errors

| Rust `CoreError` variant | Python exception | Raised when |
| :--- | :--- | :--- |
| `PolicyInvalid(Vec<String>)` | `PolicyValidationError` | Policy parse or semantic validation fails |
| `SchemaMismatch { column, detail }` | `SchemaMismatchError` | Missing QI or entity key column; unsupported Arrow type |
| `UnclassifiedColumn { columns, demographic_hint }` | `UnclassifiedColumnError` (with `UnregisteredQuasiIdentifierAlert` as `__cause__` when hinted) | Unknown column in `ENFORCE` |
| `ScrubVerification { failures }` | `ScrubVerificationError` | Identifier checks fail |
| `BatchRejected { reasons }` | `BatchRejectedError` | `ALL_OR_NOTHING` with `REJECT` |
| `NeedsReevaluation` | internal (handled by the gate) | Decrements since plan base (P1) |
| `IndexInconsistency { class_count }` | `IndexInconsistencyError` (logged; batch spooled) | Cross-check failure |
| `SnapshotFormat`, `SnapshotCorrupt`, `SnapshotPolicyMismatch` | `SnapshotError` subclasses | Snapshot load failures |
| `SpoolFull`, `SpoolCrypto` | `SpoolFullError`, `SpoolError` | Spool limits and decryption failures |
| `KeyMissing { name }` | `ConfigurationError` | Required key absent |
| `Internal(String)` / panic | `EngineFaultError` | Bugs |

Python-only exceptions: `CommitConflictError`, `CommitFailedError`, `CapabilityNotSupportedError`, `EnforcementPointError`, `EnforcementPointWarning` (warning category). All exceptions derive from `AegisError`. Messages follow LLR-OPS-009.

---

## 15. Profiler, CLI, Metrics and Logging

### 15.1 Profiler

| ID | Requirement |
| :--- | :--- |
| LLR-PRO-001 | All profiling computation runs in an in-process DuckDB connection over Arrow data obtained from the adapter (`describe_schema`, `sample`, and `open_snapshot` for full estimates). For the DuckDB adapter the same connection may query the table directly. |
| LLR-PRO-002 | Name patterns (case-insensitive regular expressions) live in `profiler/classify.py` as module constants: direct identifier (`ssn`, `social`, `mrn`, `medical_record`, `email`, `e_mail`, `phone`, `mobile`, `first_name`, `last_name`, `full_name`, `passport`, `license_no`), QI (`age`, `birth`, `dob`, `sex`, `gender`, `race`, `ethnic`, `zip`, `postal`, `postcode`, `marital`, `occupation`, `education`), demographic dates (`birth`, `dob`, `admission`, `admit`, `discharge`, `death`, `service_date`), operational (`_at$`, `^ingested_`, `^etl_`, `batch_id$`, `row_version`, `^_aegis_`). |
| LLR-PRO-003 | Token-shape detection for proposing `KEYED_TOKEN`: at least 95% of non-null sample values share the same length and character class, and either share a common prefix of at least 2 characters or use only `[A-Za-z0-9_-]`. Fixed-length hex of 32, 40 or 64 characters is proposed as `UNKEYED_HASH` (the steward may change it to `KEYED_TOKEN` with attestation). |
| LLR-PRO-004 | Quarantine-rate estimate (full): `SELECT sum(c) FILTER (WHERE c < k) / sum(c) FROM (SELECT <qis>, count(*) AS c FROM t GROUP BY ALL)`, with `count(DISTINCT entity_key)` for `ENTITY`. Coarsening suggestions substitute one QI at a time with its one-step-coarser expression: integers `(v // 5) * 5` then `// 10`; dates `date_trunc('month', v)` then `'year'`; ZIP-like strings `left(v, 3)`. |
| LLR-PRO-005 | Output: `policy.json` (draft) and `profile-report.json` (classification reasons per column, proposed forms, cliques with NMI values, estimates, suggestions), both mode 0600. |

### 15.2 CLI (`cli/main.py`)
`argparse` with subcommands per spec Section 6.20. Every command accepts `--json` for machine-readable output and `--log-level`. Exit codes per spec. P0 commands: `init` (calls `adapter.prepare()` after confirmation, `--yes` to skip), `profile`, `policy validate`, `audit`, `shadow-report`, `benchmark`, `inspect`, `quarantine drain`, `quarantine reevaluate`, `spool drain`, `snapshot inspect`, `stage1 inspect`.

`aegis audit` builds an engine from `--baseline` (Parquet, CSV or Arrow IPC), evaluates `--candidates` as one batch with a `MemoryAdapter`, prints counts by reason, and exits 1 if any row would be quarantined.

### 15.3 Metrics and Logging

| ID | Requirement |
| :--- | :--- |
| LLR-MET-001 | Rust keeps `AtomicU64` counters and a fixed-bucket histogram (seconds: 0.0001, 0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10) per spec AEG-OBS-001. `Engine.metrics()` returns a flat dict. |
| LLR-MET-002 | `metrics.py` registers a custom `prometheus_client` collector that reads `Engine.metrics()` at scrape time. `AegisGate.serve_metrics(port)` optionally starts the exporter. |
| LLR-LOG-001 | Python logging only (the Rust core does not log in production builds). Formatter: `[%(levelname)s] %(asctime)s %(message)s` with `datefmt="%Y-%m-%d %H:%M:%S"` and `WARNING` rendered as `WARN`; messages are space-separated `key=value` pairs (spec Section 9.2). |
| LLR-LOG-002 | A test captures logs and metrics across the scenario suite and asserts that no fixture QI or identifier literal appears (AEG-OBS-003). |

---

## 16. Task List (Work Order)

Each task lists its scope, the spec requirements it closes, and its definition of done (DoD) in addition to LLR-OPS-003.

### 16.1 P0

| Task | Scope | Closes | Definition of done |
| :--- | :--- | :--- | :--- |
| T00 | Bootstrap (Section 2) | - | Repository on GitHub (private); CI green on an empty crate and package; `maturin develop` imports `aegis._core`. |
| T01 | Policy model, JSON Schema, semantic validation, policy hash, schema signature, Python `Policy.load` | AEG-POL-001..010, AEG-PII-001..003, AEG-SCH-003, AEG-MODE-004 | Valid and invalid fixture suites; parity test (LLR-POL-004); signature stability tests (LLR-POL-003). |
| T02 | Reference model and Hypothesis strategies (Section 17) | Test infrastructure | Reference model passes its own scenario unit tests (S1-S5, S8, S11, S12 at reference level); uses pure-Python normalization fallback for standalone verification until T13 wires `normalize_for_tests`. |
| T03 | Values and Arrow ingestion with coercions | LLR-VAL, LLR-ING | Per-type tests including invalid values and unsupported types. |
| T04 | Normalization | AEG-NRM-001..004, -009 | Unit tests per rule; idempotency proptest. |
| T05 | Generalization (opt-in) and output representation | AEG-NRM-005, -006 | Unit tests per function; idempotency proptest; S5. |
| T06 | Identifier checks | AEG-PII-004..007 | Pattern tests incl. Luhn and false-hit configuration; S9; no values in errors. |
| T07 | Dictionaries, provisional codes, class keys, class ids | AEG-NRM-007, -008, LLR-KEY | S2 at engine level; HMAC canonical bytes test vectors. |
| T08 | Stage 2 trie (EVENT), memory accounting, ceiling, hash map baseline bench | AEG-IDX-001..003, -005..007 | Trie unit tests and proptests vs a `HashMap` model; allocator accuracy test; ceiling test; `benches/stage2.rs` runs. |
| T09 | ENTITY bookkeeping | AEG-IDX-004 | S3; entity migration tests. |
| T10 | Streaming build, level order, baseline report, change replay (inserts) | AEG-IDX-008, AEG-PER-006, LLR-BLD | Build from 10M synthetic rows with bounded reader; report fields; replay equals rebuild. |
| T11 | Stage 1: quantization, Morton, interval index, refine, clique evaluation, incremental extension | AEG-SPA-002, -004..008, -010 | Proptests: no false voids vs brute force; S15 at engine level; stale-bounds test (LLR-S1-002). |
| T12 | Gate decision procedure, plan, outputs, ALL_OR_NOTHING, degraded mode, cross-check, memory spooling, schema checks | AEG-GATE-001..004, AEG-QUA-005, AEG-SPA-007, AEG-SCH-001, AEG-SCH-002 | Rust unit tests per step; both execution paths; missing-QI and unregistered-demographic-column tests. |
| T13 | PyO3 bindings and stubs | AEG-GATE-002, AEG-CON-003 (GIL) | Binding tests from Python; `_core.pyi` checked by `mypy --strict`; zero-copy test. |
| T14 | MemoryAdapter and conformance suite | AEG-ADP-001, -002, -010 | Conformance suite green for MemoryAdapter. |
| T15 | `AegisGate` orchestration: SHADOW and ENFORCE, commit lock, conflict handling, results, exceptions, commit metadata, verdict visibility | AEG-MODE-001, AEG-CON-001, -002, -004, -005, AEG-API-001..003, AEG-FLT-001, AEG-ENF-002, AEG-ADV-001 | Differential harness (Section 17.2) green at 10,000 cases on MemoryAdapter; S1, S8, S10, S12 through the gate; commit metadata read back; per-row verdicts only in the caller's `AdmissionResult`, never in logs or metrics. Note: `self._snapshotter` and `self._reconciler` may be initialized to `None` with null-checks until implemented in T17 and T19. |
| T16 | DuckDBAdapter including probe notes, Stage 1 bounds, clustered writes, both quarantine layouts, enforcement report | AEG-ADP-011, AEG-SPA-001, -009, AEG-QUA-001, -002, AEG-ENF-001 | Conformance suite green; S1 on DuckDB; S13, S14; knockout comparison test with clustering; `check_enforcement` reports embedded scope; gate refuses `ENFORCE` with `strict_enforcement` when an adapter reports foreign writers (tested with a stub adapter). |
| T17 | Snapshots, snapshotter thread, recovery, degraded-mode rebuild | AEG-PER-001..004 | S6, S7, S16, S17; crash-during-write test; SIGTERM test via CLI host. |
| T18 | Spool, drain, capacity, ephemeral warning, caller contract docs | AEG-FLT-002..005 | Encryption round trip; tamper detection; capacity test; drain idempotency. |
| T19 | Quarantine index, reconciler, release idempotency, reevaluate under new policy | AEG-QUA-003, -006, -007, AEG-CON-006 | S4; concurrent release test; retry idempotency test. |
| T20 | Profiler | AEG-PRO-001..008, AEG-MODE-003 | Classification fixture suite; clique cover determinism; estimates match brute force on fixtures. |
| T21 | CLI P0 commands | AEG-CLI (P0), AEG-MODE-002, AEG-ADV-002 | `test_cli.py` covers every command, `--json` output and exit codes; `inspect` uses the adapter's own credentials (no stored secrets), writes nothing, and its output files are mode 0600. |
| T22 | Metrics and logging | AEG-OBS-001..004, AEG-SPA-010 | Metric name and type test; log format test; LLR-LOG-002 leak test. |
| T23 | Concurrency stress and fault injection | AEG-CON-003, AEG-FLT-001, AEG-ADP-002 | 16-thread stress with the oracle; injected faults at each commit step; nightly job configured for 1,000,000 cases. |
| T24 | Benchmark protocol, Stage 2 ADR, report | AEG-PERF-001..007, AEG-MEM-001..002, AEG-IDX-005 | `benchmarks/run_protocol.py` produces the report of spec Section 10.4; ADR 0001 written; deviations from provisional targets reported to the owner. |
| T25 | Documentation and example | spec Sections 3, 5, 9 | `docs/architecture.md`, `threat-model.md`, `operations.md` (including the caller contract and key management), README quick start, `examples/duckdb_streaming_gate.py` runs in CI. |

Independent pairs that may run in parallel: T03-T06 after T01; T20 after T13; T22 after T15.

### 16.2 P1 (summary; detailed low-level requirements to be added as version 1.1 of this document before P1 starts)

| Task | Scope |
| :--- | :--- |
| T30 | DeltaAdapter (AEG-ADP-020), Stage 1 from `add.stats` |
| T31 | Change hydration, foreign-write detection, T2 topology (AEG-ENF-003) |
| T32 | Deletions: `retract()`, `STRICT` and `EVENTUAL`, erosion events (AEG-DEL-001..005) |
| T33 | `verify-index` (AEG-ENF-004) |
| T34 | Audit ledger: chain, signatures, anchoring, verify (AEG-AUD-001..005) |
| T35 | Encryption at rest for snapshots and quarantine checks (AEG-PER-005, AEG-QUA-004), retention and erasure (AEG-QUA-008) |
| T36 | Iceberg catalog proxy (AEG-ADP-021, -022) |
| T37 | OracleAdapter and M5 monitoring (AEG-ADP-030, AEG-MODE-005) |
| T38 | 24-hour soak (spec Section 10.5) |

### 16.3 P2 (summary)
T40 C ABI spike and crate; T41 Spark helper with driver-side merge; T42 provenance and burst controls; T43 network response-time floor.

---

## 17. Test Infrastructure

### 17.1 Reference Model (`tests/reference_model.py`)

```python
class ReferenceModel:
    """Plain-Python oracle for spec Section 4. Clarity over speed."""
    def __init__(self, policy: dict) -> None: ...
    def load_history(self, rows: list[dict]) -> None: ...
    def evaluate(self, batch: list[dict], *, degraded: bool = False,
                 bounds: list[dict] | None = None) -> list[tuple[str, str | None]]: ...
    def commit(self, batch: list[dict], verdicts: list[tuple[str, str | None]]) -> None: ...
    def release_candidates(self) -> list[tuple]: ...
    def release(self, class_key: tuple) -> list[dict]: ...
    def storage_counts(self) -> dict[tuple, int]: ...
```

| ID | Requirement |
| :--- | :--- |
| LLR-REF-001 | Counts are dictionaries keyed by class-key tuples; `ENTITY` uses `dict[tuple, set[str]]`. Stage 1 is evaluated by brute-force box checks per clique. |
| LLR-REF-002 | The model may call `aegis._core.normalize_for_tests` for normalization and generalization, because those have their own explicit-expectation tests. All decision logic is implemented independently. |
| LLR-REF-003 | The model stays under about 400 lines and contains no performance optimizations. |

### 17.2 Differential Harness (`tests/test_gate_differential.py`)
A Hypothesis `RuleBasedStateMachine` with rules `admit_batch`, `restart` (snapshot then reload), `change_k`, `enter_degraded_and_rebuild`, `reconcile`, `concurrent_admit` (two batches interleaved through threads), and, for the cross-check test only, `corrupt_trie`. After each rule, the invariants of spec Section 10.2 are checked against the reference model and the adapter's stored data. Strategies in `tests/strategies.py` generate policies (d in 1..6, mixed types, optional generalization, both subject models), histories, and batches biased toward small classes near k, duplicates, nulls, novel values, invalid values and identifier columns with occasional raw values.

### 17.3 Fixtures
* `tests/fixtures/policies/valid/*.json`, `invalid/*.json` with an expected-error file each.
* `tests/fixtures/margaret_holden/`: the 55-row baseline and 21-row stream of scenario S1.
* No external downloads in CI. `benchmarks/run_protocol.py` downloads NYC TLC and UCI datasets into a cache directory on demand.

---

## 18. Global Definition of Done for P0

1. Every P0 requirement in the spec has at least one passing test whose name or docstring cites the requirement id.
2. Nightly differential run: 1,000,000 cases, zero mismatches.
3. Benchmark report published in `benchmarks/reports/`, ADR 0001 merged, provisional targets confirmed or revised with the owner.
4. `docs/deviations.md` reviewed with the owner; no open deviations.
5. Example pipeline runs end to end in CI against DuckDB.
6. A tagged release `v0.1.0` with built wheels attached to the GitHub release.

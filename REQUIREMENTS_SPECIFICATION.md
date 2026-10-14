# Project Aegis: System Requirements Specification
**Document Version:** 2.3.0  
**Classification:** Engineering Design & Implementation Specification  
**Target Repository:** `/home/pavan/aegis`  
**Distribution:** Internal Engineering / Prototype Implementation  

---

## 1. Executive Summary & Product Overview

### 1.1 Product Definition
**Aegis** is a high-throughput, in-memory admission control engine for transactional databases and cloud lakehouses. Built with a core Rust engine and native Python bindings, Aegis sits directly in the write path of data pipelines, evaluating incoming streaming micro-batches and bulk ETL commits in real time to enforce strict statistical de-identification invariants ($k$-anonymity) prior to disk commit.

### 1.2 The Problem Aegis Solves
When enterprise data platforms ingest streaming micro-batches (e.g., patient records, financial transactions, or telematics telemetry), individual records frequently arrive as isolated demographic combinations with zero historical peers. 

Committing an unmasked singleton row into persistent storage creates an immediate compliance and privacy breach under HIPAA Expert Determination and GDPR:
* **Sweeney Voter-Roll Linkage:** In 1997, Latanya Sweeney demonstrated that 87% of the US population can be uniquely re-identified by a 3-attribute quasi-identifier tuple: `{5-digit ZIP, Gender, Date of Birth}`.
* **Failure of Full Table Scans (FTS):** Verifying demographic rarity via database SQL queries (`SELECT COUNT(*) ... GROUP BY ...`) requires opening and scanning gigabytes of historical Parquet files or tablespaces, imposing multi-second latency ($>3,000\text{ ms}$) that blocks real-time write pipelines.
* **Failure of Probabilistic Filters (Bloom Filters & HLL++):** Standard Bloom filters produce false positives on set membership ($FP \approx 1\%$), which invert into compliance false negatives ($FN > 0$)—falsely declaring an unseen singleton to be safe and committing cleartext data to disk. HyperLogLog sketches suffer from compounding inclusion-exclusion noise ($\sigma \approx 19,270$ records on 2.37M rows), completely swamping small compliance thresholds ($k = 5$).

### 1.3 Core Engineering Mandates
Aegis replaces both full table scans and probabilistic sketches with a deterministic, two-stage in-memory architecture:
1. **Zero Compliance False Negatives ($FN = 0$):** No unsafe record ($c_{\text{hist}} + c_{\text{batch}} < k$) is ever admitted to storage.
2. **Sub-Microsecond Latency:** Mean per-record evaluation latency $\le 4.0\,\mu\text{s}$ (over $800,000\times$ faster than disk queries).
3. **Zero Disk I/O During Ingestion:** Gating decisions are computed entirely in RAM against catalog metadata and in-memory structures without reading stored data files.
4. **Universal Database Extensibility:** An abstract adapter interface allowing Aegis to guard any underlying database engine (embedded engines like DuckDB, enterprise relational databases like Oracle and PostgreSQL, or cloud lakehouses like Delta Lake and Apache Iceberg).

---

## 2. Mathematical & Algorithmic Foundations

### 2.1 The $k$-Anonymity Admission Invariant
Let $Q = \{q_1, q_2, \dots, q_d\}$ be the set of monitored quasi-identifier attributes.
Let $D_{\text{hist}}$ be the existing committed corpus in the database.
For any incoming micro-batch $\Delta R = \{r_1, r_2, \dots, r_m\}$, let:
* $c_{\text{hist}}(t) = |\{r \in D_{\text{hist}} : \pi_Q(r) = t\}|$ be the historical frequency of tuple $t$.
* $c_{\text{batch}}(t) = |\{r \in \Delta R : \pi_Q(r) = t\}|$ be the within-batch frequency of tuple $t$.

**The Core Invariant:**
$$\forall r \in \Delta R, \quad c_{\text{hist}}(\pi_Q(r)) + c_{\text{batch}}(\pi_Q(r)) \ge k$$

If the combined frequency is strictly less than $k$, the record violates $k$-anonymity and is quarantined.

### 2.2 Dual-Stage Evaluation Pipeline

```
                              INCOMING MICRO-BATCH (ΔR)
                                          │
                                          ▼
                      ┌───────────────────────────────────────┐
                      │    STAGE 1: SPATIAL VOID GATE         │
                      │    (Morton Space-Filling Curve)       │
                      │                                       │
                      │ • Linearize Q-IDs into 1D Morton code │
                      │ • Binary search file bounds [z_min, z_max]
                      └───────────────────┬───────────────────┘
                                          │
                      ┌───────────────────┴───────────────────┐
                      │ Point lands in negative space         │ Point falls inside file span
                      │ void gap (Theorem 3)                  │ or marginal bounds
                      ▼                                       ▼
            QUARANTINE IMMEDIATELY                ┌───────────────────────────────────┐
            c_hist ≡ 0 mathematically proven      │  STAGE 2: ALGEBRAIC GROUND TRUTH  │
            Latency: 0.04 μs | 0 bytes disk I/O   │   (Adaptive Radix Prefix Trie)    │
                                                  │                                   │
                                                  │ • O(d) depth pointer walk         │
                                                  │ • Exact integer count retrieval   │
                                                  └─────────────────┬─────────────────┘
                                                                    │
                                            ┌───────────────────────┴───────────────────────┐
                                            │ c_hist + c_batch >= k                         │ c_hist + c_batch < k
                                            ▼                                               ▼
                                      ADMIT BATCH                                     QUARANTINE BATCH
                                Commit to Database Engine                             Route to Isolation Log
```

#### Stage 1: Spatial Gating via Morton Space-Filling Curves
* High-cardinality and numerical attributes are normalized to $B$-bit unsigned integers ($B = 16$).
* The coordinate vector $\mathbf{x} = (x_1, \dots, x_d)$ is linearized into a 1D Morton code $z \in [0, 2^{Bd}-1]$ via bit-level interleaving:
  $$z(\mathbf{x}) = \sum_{j=0}^{B-1} \sum_{i=1}^d \text{bit}_j(x_i) \cdot 2^{j \cdot d + (i - 1)}$$
* Each historical data partition or file $f$ records its 1D bounding interval $I_f = [z_{\min}(f), z_{\max}(f)]$.
* **Theorem 3 (Negative Space Soundness):** If an incoming candidate's Morton coordinate lands in a gap between all file intervals:
  $$z(\pi_Q(r)) \notin \bigcup_{f} I_f \implies \forall f, \quad \pi_Q(r) \notin f \implies c_{\text{hist}}(\pi_Q(r)) \equiv 0$$
  This proves unconditional zero frequency in $O(\log M)$ binary search time with **0 bytes disk I/O**.

#### Stage 2: Algebraic Verification via In-Memory Prefix Trie
* **Theorem 4 (The Cartesian Spoof):** In high dimensions ($d \ge 4$), 1D Morton intervals enclose over $99.999\%$ empty dead space. A candidate point with common marginals can land inside File #1's 1D span despite having zero matching records in multi-dimensional space.
* **Stage 2 Resolution:** An in-memory, compressed Adaptive Radix Trie stores the exact set of non-zero quasi-identifier paths and their integer frequencies.
* Nodes represent dimension values along path $q_1 \to q_2 \to \dots \to q_d$.
* Leaf nodes store the exact frequency integer $c_{\text{hist}}$.
* Traversal requires $O(d)$ steps (typically 4–7 pointer dereferences), retrieving exact ground truth in $0.08\,\mu\text{s}$ to $3.8\,\mu\text{s}$ in RAM.

---

## 3. Quasi-Identifier Determination, Automated Profiling & Schema Evolution

### 3.1 Hybrid Policy Model: Configuration with Intelligent Fallback
Aegis determines which columns act as quasi-identifiers using a **Hybrid Policy Model**:
1. **Explicit Policy Declaration (Primary):** Data engineers or compliance officers define a machine-readable policy (`aegis_policy.json` or YAML) or declare columns in Python/Rust configuration (e.g., `quasi_identifiers = ["age", "zip_code", "sex", "hours_worked"]`).
2. **Automated Two-Tier Catalog Profiler (Fallback & Auto-Discovery):** If a table has no pre-existing policy, Aegis executes an automated discovery workflow:
   * **Tier 1 (Database Catalog Discovery):** Queries standard database catalog metadata (`information_schema.columns`, Oracle `ALL_TAB_COLUMNS`, or Iceberg/Delta schema definitions) for column names, data types, nullability, and database comments (e.g. `COMMENT ON COLUMN patients.zip IS 'aegis:qi'`).
   * **Tier 2 (Statistical Sample Profiling):** Reads a lightweight statistical sample (default: $10,000$ rows) to compute distinct-value ratios, cardinality, and distribution entropy.
   * **Policy Export:** Automatically exports a complete machine-readable `aegis_policy.json` file that can be committed to Git or edited programmatically.

### 3.2 Four-Tier Column Classification & Direct Identifier Separation
To eliminate false alarms and avoid accidental 100% quarantine rates, Aegis employs a multi-signal classifier that separates columns into four distinct categories:

| Column Category | Definition & Examples | Classification Rules | Aegis Handling |
| :--- | :--- | :--- | :--- |
| **1. Direct Identifiers (PII)** | Unique keys: `ssn`, `mrn`, `patient_id`, `email`, `phone`, `uuid`. | High uniqueness ($U/N > 0.95$) OR regex match against direct PII patterns. | **Excluded from $k$-anonymity tuple.** Issued as an audit warning (should be pseudonymized/tokenized upstream). |
| **2. Quasi-Identifiers (Indirect Identifiers)** | Demographics: `age`, `zip_code`, `sex`, `race`, `occupation`, `admission_date`. | Matches HIPAA 18 Safe Harbor demographics AND intermediate cardinality ($1 < U < 0.95N$). | **Tracked in Spatial-Trie Engine.** Governs $k$-anonymity admission gating. |
| **3. Inert Operational Metadata** | Pipeline fields: `created_at`, `ingested_at`, `row_version`, `etl_batch_id`. | Matches operational naming patterns (`*_timestamp`, `*_id`, `version`) and pipeline conventions. | **Ignored by Gate.** Passes through without affecting $k$-anonymity counts. *Timestamps are NOT treated as QIs by default.* |
| **4. Sensitive Payload** | Confidential outcomes: `diagnosis_code`, `salary`, `lab_result`, `clinical_notes`. | High-entropy continuous text, diagnosis codes, or clinical outcome measurements. | **Pass-Through Payload.** Preserved intact in production commit; evaluated for $l$-diversity if configured. |

### 3.3 Continuous Attributes & Machine-Configurable Granularity
Continuous quasi-identifiers (such as continuous numerical values or demographic event dates) can cause artificial singletons if evaluated as raw microsecond/floating-point literals. Aegis applies intelligent default binning with full machine configurability:

* **Demographic Dates vs. Operational Timestamps:**
  * Operational ingestion timestamps (`created_at`) are excluded entirely.
  * Real demographic dates (e.g., `date_of_birth` or `admission_date`) are automatically truncated to standard compliance granularity: `day` (YYYY-MM-DD), `month` (YYYY-MM), or `year` (YYYY).
* **Continuous Numerical Variables:**
  * Continuous metrics (e.g. `income` or `hours_worked`) are quantized to $B$-bit integers via linear min-max binning or rounded to configurable decimal precision.
* **Machine Configurability:**
  * Every binning rule is exposed in the machine-readable `aegis_policy.json`:
    ```json
    {
      "table_name": "clinical_encounters",
      "k_threshold": 5,
      "quarantine_mode": "AUGMENTED",
      "quasi_identifiers": [
        {"column": "age", "type": "integer", "bin_width": 1},
        {"column": "zip_code", "type": "string", "prefix_length": 5},
        {"column": "admission_date", "type": "date", "granularity": "day"},
        {"column": "hours_worked", "type": "float", "rounding_decimals": 0}
      ],
      "direct_identifiers_excluded": ["patient_id", "mrn"],
      "operational_metadata_ignored": ["ingested_at", "batch_uuid"]
    }
    ```

### 3.4 Schema Evolution, Drift & Signature Validation
In production databases, tables evolve over time via DDL alterations (`ALTER TABLE ADD COLUMN`) or streaming JSON payload drift. Aegis handles schema evolution deterministically:

1. **Cryptographic Schema Signature:**
   * Aegis computes a SHA-256 signature of the tracked quasi-identifier schema (column names, ordered sequence, and target data types).
2. **Missing Quasi-Identifiers:**
   * If an incoming batch is missing a required quasi-identifier column, Aegis immediately halts with a `SchemaMismatchError`. A commit cannot be proven compliant without all required quasi-identifiers.
3. **Novel Column Detection:**
   * When an incoming batch contains columns not present in the active policy:
     * *If the column matches known operational metadata patterns:* Aegis passes it through safely to the database commit.
     * *If the column matches demographic quasi-identifier patterns (e.g., a new `ethnicity` or `marital_status` column):* Aegis does not silently ignore it. Silently ignoring a new demographic attribute creates an unmonitored privacy leak. Aegis halts or issues a high-priority `UnregisteredQuasiIdentifierAlert`, requiring an updated, approved policy file before background re-indexing incorporates the new dimension.

---

## 4. High-Performance Language Architecture: Rust Core & PyO3 Bindings

To maximize throughput without compromising on systems integration, Aegis is built as a **Dual-Crate Cargo Workspace with Maturin**:

```
aegis/
├── Cargo.toml                      # Root Cargo workspace manifest
├── pyproject.toml                  # Maturin / PEP 517 build configuration
├── README.md
├── LICENSE
├── requirements.txt
├── requirements-dev.txt
│
├── crates/
│   ├── aegis-core/                 # 100% Pure, Safe Rust algorithmic kernel
│   │   ├── Cargo.toml              # Produces rlib and cdylib (libaegis.so)
│   │   └── src/
│   │       ├── lib.rs
│   │       ├── morton.rs           # Fast SIMD bit-interleaving & binary search
│   │       ├── trie.rs             # Compressed Adaptive Radix Trie
│   │       ├── spatial.rs          # Negative space void gap evaluator
│   │       ├── engine.rs           # Hybrid coordinator
│   │       ├── snapshot.rs         # Zero-copy binary serialization (bincode / rkyv)
│   │       ├── staging.rs          # 50 ms staged concurrency coordinator
│   │       └── c_abi.rs            # Extern "C" bindings for Oracle PL/SQL callouts
│   │
│   └── aegis-py/                   # PyO3 Python extension crate
│       ├── Cargo.toml
│       └── src/
│           └── lib.rs              # Zero-copy PyArrow & Python bindings
│
├── python/                         # High-level Python SDK & database adapters
│   └── aegis/
│       ├── __init__.py             # Public exports (AegisGate, QuarantineMode, etc.)
│       ├── config.py
│       ├── exceptions.py
│       ├── models.py               # Typed dataclasses
│       │
│       ├── adapters/               # Pluggable database adapters
│       │   ├── __init__.py
│       │   ├── base.py             # Abstract BaseDatabaseAdapter
│       │   ├── duckdb_adapter.py   # In-process DuckDB engine integration
│       │   ├── oracle_adapter.py   # Enterprise Oracle Database client wrapper
│       │   ├── delta_adapter.py    # Delta Lake Parquet and _delta_log integration
│       │   └── memory_adapter.py   # Pure Arrow/Python testing adapter
│       │
│       └── cli/                    # Full operational CLI suite
│           ├── __init__.py
│           └── main.py             # Commands: audit, benchmark, inspect
│
├── examples/                       # Runnable reference implementations
│   ├── duckdb_streaming_gate.py    # Zero-dependency local streaming demo
│   ├── oracle_clinical_gate.py     # Enterprise Oracle EHR simulation
│   └── deltalake_s3_gate.py        # Cloud object storage ingestion gate
│
└── tests/                          # Automated pytest suite
    ├── conftest.py
    ├── test_morton.py              # Bit interleaving and reverse decomposition tests
    ├── test_prefix_trie.py         # Trie insertion, lookup, memory, thread-safety
    ├── test_hybrid_engine.py       # Stage 1 + Stage 2 integrated pipeline tests
    ├── test_duckdb_adapter.py      # End-to-end DuckDB commit & quarantine tests
    ├── test_oracle_adapter.py      # Oracle adapter mock/real execution tests
    └── test_drift_compliance.py    # Strict k-anonymity fuzzing and zero-slip verification
```

### 3.1 Dual-Output Build Targets
1. **Python Wheel (`maturin develop` / `pip install -e .`):** Compiles `crates/aegis-py` and installs the Python extension module seamlessly.
2. **Native C Shared Library (`cargo build -p aegis-core --release`):** Produces `target/release/libaegis.so` exporting clean `extern "C"` functions (`aegis_engine_create`, `aegis_engine_eval`, `aegis_engine_destroy`). This enables direct callouts from Oracle Database via PL/SQL `extproc` or C/C++ applications.

---

## 5. Component Technical Specifications

### 4.1 Data Models & Quarantine Modes (`python/aegis/models.py`)
```python
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional
from enum import Enum

class GateVerdict(str, Enum):
    APPROVED = "APPROVED"
    QUARANTINED = "QUARANTINED"
    PARTIAL = "PARTIAL"

class QuarantineMode(str, Enum):
    AUGMENTED = "AUGMENTED"    # Default: Original schema + _aegis_* audit columns
    JSON_BLOB = "JSON_BLOB"    # Generic (id, payload_json, quarantined_at, reason)

@dataclass(frozen=True)
class QuarantineRecord:
    record_index: int
    payload: Dict[str, Any]
    observed_historical_count: int
    batch_count: int
    required_threshold: int
    rejection_stage: str  # "SPATIAL_VOID_GATE" or "ALGEBRAIC_TRIE_TRAP"
    rejection_reason: str
    timestamp: float

@dataclass
class AdmissionResult:
    total_records: int
    admitted_count: int
    quarantined_count: int
    verdict: GateVerdict
    latency_microseconds: float
    quarantine_records: List[QuarantineRecord] = field(default_factory=list)
```

### 4.2 Quarantine Handling: Row-Level Partitioning
When an incoming micro-batch contains a mixture of safe and violating records:
* **No Pipeline Blocking:** Aegis performs row-level segregation. Safe records ($c_{\text{hist}} + c_{\text{batch}} \ge k$) are approved and committed immediately to the production database table.
* **Quarantine Diversion:** Violating records ($c < k$) are diverted to a dedicated quarantine isolation table (`${table_name}_quarantine`) with audit metadata.

### 4.3 High-Dimensionality: Subspace Clique Decomposition
When tracked quasi-identifiers exceed 6 dimensions ($d > 6$):
* To prevent exponential trie expansion and 64-bit Morton overflow, Aegis automatically decomposes $Q$ into overlapping marginal cliques (e.g., $S_1 = \{\text{Age}, \text{Sex}, \text{ZIP}\}$, $S_2 = \{\text{ZIP}, \text{Occupation}, \text{Hours}\}$).
* **Theorem 5 (Subspace Monotonicity):**
  $$\pi_{S_1}(r) = \pi_{S_1}(t) \impliedby \pi_Q(r) = \pi_Q(t) \implies c_{\text{hist}, Q}(t) \le c_{\text{hist}, S_1}(\pi_{S_1}(t))$$
  If a candidate record is a singleton in any low-dimensional sub-clique, its frequency in the full 20-dimensional space is mathematically guaranteed to be $\le 0$. This allows lightweight 3D-4D sub-tries to filter outliers in nanoseconds while keeping RAM usage below $20\text{ MB}$.

---

## 6. Heavy Stream & Large-Batch Architectural Scaling

### 5.1 Algorithmic Invariance Across Commit Sizes
Aegis uses the **exact same dual-stage mathematical algorithm** (Morton spatial gating + in-memory prefix trie) for both small micro-batches ($N = 100$) and massive bulk loads ($N = 10,000,000$). However, the **execution pattern shifts from sequential point queries to vectorized set algebra**.

### 5.2 Heavy Streams & Large Commits: Vectorized Pre-Aggregation
When commit sizes scale into hundreds of thousands or millions of rows per batch, evaluating records sequentially introduces unnecessary interpreter overhead. Aegis employs **Vectorized In-Batch Pre-Aggregation**:

1. **Cardinals vs. Rows:** In a bulk commit of $1,000,000$ records ($\Delta R$), the number of unique quasi-identifier combinations $U = |\pi_Q(\Delta R)|$ is typically orders of magnitude smaller than $N$ due to demographic clustering ($U \ll N$).
2. **Vectorized Aggregation:** Using PyArrow / Polars kernel primitives, Aegis executes a vectorized `group_by(Q).count()` in milliseconds, producing equivalence class pairs $(t_i, c_{\text{batch}}(t_i))$.
3. **The Intrinsic Satisfaction Short-Circuit:**
   $$\text{If } c_{\text{batch}}(t_i) \ge k \implies c_{\text{hist}}(t_i) + c_{\text{batch}}(t_i) \ge k \quad \text{UNCONDITIONALLY}$$
   Any group of records that already numbers $\ge k$ within the incoming batch itself **satisfies $k$-anonymity intrinsically**. These records **bypass the historical index entirely** and are pre-approved in $0\,\mu\text{s}$.
4. **Boundary Probe Reduction:** Only tuples where $c_{\text{batch}}(t_i) < k$ probe the historical Spatial-Trie. For a 1,000,000-record batch, this reduces historical index queries from 1,000,000 individual row checks to only a few thousand boundary probes, keeping total batch gating latency under $50\text{ ms}$.

### 5.3 Dynamic Commit-Size Discrimination & Cost Model
Aegis discriminates between small and large commits automatically using a **Batch Crossover Threshold ($\tau$, default $\tau = 1,000$ records)** derived from an empirical cost model:

* **Cost of Sequential Point Execution:**
  $$T_{\text{seq}}(N) = N \cdot t_{\text{point}} \approx N \times 0.10\,\mu\text{s}$$
* **Cost of Vectorized Pre-Aggregation:**
  $$T_{\text{vec}}(N) = T_{\text{setup}} + T_{\text{hash\_agg}}(N) + U_{\text{boundary}} \cdot t_{\text{point}}$$
  where $T_{\text{setup}} \approx 80\,\mu\text{s}$ (hash table provisioning in PyArrow/Polars) and $U_{\text{boundary}} \ll N$.

**The Decision Rule:**
1. **Micro-Batch Fast-Path ($N < \tau$):** When batch size is below the threshold, the fixed overhead of provisioning hash aggregation tables exceeds the cost of direct trie traversal. Aegis executes the **Sequential Fast-Path**, evaluating tuples directly in $<10\,\mu\text{s}$.
2. **Vectorized Aggregation Path ($N \ge \tau$):** When batch size reaches or exceeds $\tau$, the cost of row-by-row Python iteration dominates. Aegis triggers the **Vectorized Aggregation Path**, collapsing identical tuples via SIMD kernels and short-circuiting intrinsically compliant clusters ($c_{\text{batch}} \ge k$).
3. **Data Format Awareness:**
   * If incoming records arrive as a native `pyarrow.Table` or `duckdb` Arrow stream, Aegis biases toward the vectorized path even at smaller sizes ($N \ge 250$).
   * If incoming records arrive as a Python list of dictionaries or single-row webhooks, Aegis routes directly to the sequential point fast-path to avoid conversion overhead.

### 5.4 Non-Streaming & Bulk Initial Ingestion
For initial warehouse loading or nightly batch ETL (e.g. 50M historical records):
* **Linear Bulk Construction (`bulk_load`):** Aegis constructs the prefix trie directly from sorted column dictionaries in $O(N)$ linear time without repetitive dynamic tree reallocations.
* **Storage Independence:** The trie stores unique equivalence classes and their frequency counts, **not raw payload records**. In a corpus of 50M records, demographic zipfian distributions cap unique equivalence classes at a few hundred thousand entries, maintaining total RAM usage under $25\text{ MB}$.

### 5.5 Distributed Scaling (Apache Spark, Ray, and Flink)
For distributed clusters processing massive workloads across dozens of nodes:
* **Broadcastable In-Memory Engine:** Because the compressed Aegis prefix trie is only $14\text{ MB}$, the entire engine is **read-only during evaluation** and can be broadcast across distributed workers:
  ```python
  # Apache Spark execution pattern
  broadcast_gate = sc.broadcast(aegis_engine)
  
  def evaluate_partition(rows):
      return broadcast_gate.value.evaluate_batch(rows)
      
  evaluated_df = input_df.mapPartitions(evaluate_partition)
  ```
* **Zero Worker Synchronization:** Each Spark/Ray executor evaluates its local partition in RAM without network shuffles, coordination locks, or remote catalog roundtrips.
* **Driver-Level Commit:** Partition-level approved counts are aggregated at the driver during transaction finalization to atomically update the catalog state.

---

## 7. Concurrency, Race Conditions & Cold-Start Persistence

### 7.1 Concurrency Model: Snapshot Isolation with 50 ms Staging Buffer
In multi-threaded ingestion environments:
* **Read-Heavy Snapshot Isolation:** Multiple worker threads evaluate candidate micro-batches concurrently against committed trie state without acquiring write locks.
* **Monotonic Safety Guarantee:** Historical counts only increase upon approved commits ($\Delta c \ge 0$). Evaluating against committed snapshots can never over-estimate counts; therefore, **concurrency mathematically cannot cause a compliance false negative ($FN = 0$ is preserved)**.
* **Staged Buffer Coordinator (Preventing Concurrent False Positives):** If a batch contains borderline records that are sub-threshold ($c < k$), rather than immediately dumping them to quarantine, Aegis holds them in a thread-safe in-memory staging coordinator for a configurable window (default **50 ms**). If another concurrent streaming thread delivers matching sibling records within the window, they combine to satisfy $k$-anonymity and commit together.

### 7.2 Persistence & Cold-Start Recovery
* **Binary Snapshot Sidecar:** Aegis serializes its in-memory Rust trie into a compact binary snapshot file using zero-copy serialization (`bincode` / `rkyv`).
* **Microsecond Cold-Start:** Loading a 14 MB binary snapshot takes $<10\text{ ms}$ on service startup, restoring the admission gate immediately without querying the persistent database.
* **Replay & Fallback:** If the snapshot is missing or stale, Aegis falls back to loading historical records from the target database adapter in a linear bulk pass.

---

## 8. Pluggable Database Adapters

### 8.1 Abstract Adapter Contract (`aegis.adapters.base`)
```python
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
import pyarrow as pa
from aegis.models import QuarantineMode

class BaseDatabaseAdapter(ABC):
    """Abstract interface defining the contract for all storage integrations."""

    def __init__(
        self, 
        table_name: str, 
        quasi_identifiers: List[str], 
        k_threshold: int = 5,
        quarantine_mode: QuarantineMode = QuarantineMode.AUGMENTED
    ):
        self.table_name = table_name
        self.quasi_identifiers = quasi_identifiers
        self.k_threshold = k_threshold
        self.quarantine_mode = quarantine_mode

    @abstractmethod
    def connect(self) -> None:
        """Initializes database connection or verifies storage directory."""
        pass

    @abstractmethod
    def fetch_historical_baseline(self) -> pa.Table:
        """Retrieves historical committed records for initial in-memory indexing."""
        pass

    @abstractmethod
    def write_approved_records(self, records: pa.Table) -> int:
        """Writes approved records to the production database table."""
        pass

    @abstractmethod
    def write_quarantine_records(self, quarantined_rows: List[Dict[str, Any]]) -> int:
        """Routes rejected records to an isolated quarantine table or dead-letter queue."""
        pass
```

### 8.2 Embedded Analytics Adapter (`aegis.adapters.duckdb_adapter`)
* Connects via `duckdb` (either `:memory:` or a local `.duckdb` database file).
* Uses zero-copy Arrow registration via `duckdb.arrow()`.
* Supports both `AUGMENTED` and `JSON_BLOB` quarantine table creation.
* Serves as the primary zero-dependency trial engine for automated test suites.

### 8.3 Enterprise Relational Adapter (`aegis.adapters.oracle_adapter`)
* Uses `python-oracledb` in thin or thick mode.
* Intercepts batch writes before SQL transmission:
  * Approved rows are committed via bulk `cursor.executemany("INSERT INTO ...")`.
  * Quarantined rows are written to an Oracle isolation table: `${table_name}_QUARANTINE`.
* Enforces atomic transaction boundaries (rolls back production insert if an unhandled failure occurs).

### 8.4 Cloud Lakehouse Adapter (`aegis.adapters.delta_adapter`)
* Uses `deltalake` (Rust/Python engine).
* Reads historical Parquet files and metadata from `_delta_log/`.
* Writes approved micro-batches via `write_deltalake(..., mode="append")`.
* Quarantined records are isolated in `${table_uri}/_quarantine/` as separate audit Parquet files.

---

## 9. Non-Functional & Operational Requirements

### 9.1 Performance Benchmarks
* **Single-Core Throughput:** $\ge 120,000\text{ records/second}$.
* **Latency Profile:**
  * Out-of-Domain Outliers (Stage 1 Spatial Knockout): $\le 0.05\,\mu\text{s}$.
  * In-Domain Common Records (Stage 2 Trie Walk): $\le 0.10\,\mu\text{s}$.
  * Singleton Trie Traps (Full Depth Traversal): $\le 4.00\,\mu\text{s}$.
* **Zero Disk I/O:** 0.00 MB read from disk during real-time admission evaluation.

### 9.2 Memory Budget
* For a historical corpus of $1,000,000$ unique quasi-identifier combinations ($d = 5$), the compressed prefix trie must not exceed **25 MB RAM**.

---

## 10. Enterprise Security, Fault Resilience & Audit Defense

### 10.1 Fault Resilience: Fail-Closed with Emergency Dead-Letter Spooling
In mission-critical enterprise environments, unexpected engine faults (such as memory exhaustion, adapter disconnects, or unhandled exceptions) must never compromise privacy:
* **The Non-Negotiable Invariant:** Aegis operates under a strict **Fail-Closed** policy. If an admission verdict cannot be computed with 100% mathematical certainty, unverified data is **NEVER committed to the production database table** ($FN = 0$ is preserved under all conditions).
* **Emergency Dead-Letter Spooling:** Rather than failing abruptly and crashing the upstream pipeline, Aegis diverts unverified batches to an encrypted, local disk-backed Emergency Dead-Letter Spool directory (`_aegis_emergency_spool/`).
* **Recovery & Drain:** Once the Aegis engine recovers or additional RAM is allocated, an administrator or automated supervisor drains the emergency spool, evaluating each buffered batch in sequence before committing.

### 10.2 Quarantine Lifecycle: Automated Cohort Re-Evaluation & Reconciliation
Quarantined records should not remain in isolation indefinitely if subsequent streaming batches naturally complete their demographic cohort:
* **Cohort-Eligible Flagging:** When an approved commit increases historical counts ($c_{\text{hist}}$) in the prefix trie, Aegis checks if any active quarantined equivalence classes now satisfy $c_{\text{hist}} + c_{\text{quarantined}} \ge k$.
* **Automated Reconciliation:** If the threshold is satisfied, Aegis marks the quarantined records as `COHORT_COMPLIANT`.
* **Safe Promotion:** A background worker (or the CLI command `aegis quarantine drain --table <name>`) promotes these records into the production table with an audit note (`_aegis_released_at`, `_aegis_reconciled_cohort_size`), preventing data loss while preserving continuous compliance.

### 10.3 Cryptographic Audit Immutability: SHA-256 Hash-Chained Ledger
To satisfy statutory audits under HIPAA Security Rule (§ 164.312(b)) and GDPR (Article 30):
* **Tamper-Evident Ledger:** Every admission verdict (both approved commits and quarantined outliers) generates a cryptographically signed audit entry linked in an append-only hash chain:
  $$H_i = \text{SHA256}(H_{i-1} \parallel \text{Timestamp}_i \parallel \text{BatchID}_i \parallel \text{Verdict}_i \parallel \text{QuarantineMerkleRoot}_i)$$
* **Non-Repudiation:** If an insider or compromised database administrator alters, deletes, or inserts records into the quarantine table, the hash chain breaks deterministically during verification (`aegis audit verify-ledger`), proving tampering to regulatory auditors.

### 10.4 Adversarial Defense: Sybil "Cohort Stuffing" Mitigation
In an adversarial environment, an attacker attempting to learn a target victim's sensitive diagnosis might inject artificial "decoy" records beforehand to force $c_{\text{hist}} \ge k$:
* **Provenance & Source Diversity:** Aegis tracks data provider/source IDs (e.g. clinic ID, ingestion client credentials). A cohort is only considered safe if records demonstrate provenance diversity across distinct source channels.
* **Temporal Burst Anomaly Detection:** If an identical demographic combination experiences an unnatural arrival spike ($>3\sigma$ above historical baseline) from a single ingestion channel within a short time window, Aegis flags a `CohortPoisoningAnomaly`. The batch is routed to quarantine pending administrative verification.

### 10.5 Microarchitectural Privacy: Context-Aware Timing Defense
To prevent side-channel timing attacks where an external attacker measures microsecond execution differences between Stage 1 spatial knockout ($0.04\,\mu\text{s}$) and Stage 2 trie traversal ($3.8\,\mu\text{s}$):
* **Internal Database Pipelines:** Embedded adapters (DuckDB in-process, Oracle connection pool, Spark executors) run at native sub-microsecond speed without artificial padding.
* **Network-Exposed Endpoints:** When Aegis is deployed behind an HTTP REST catalog proxy or webhook receiver, Aegis applies **quantized micro-window padding and random jitter** (clamping responses to uniform $10\,\mu\text{s}$ windows), preventing external adversaries from statistically inferring internal demographic density.

---

## 11. Edge Case Handling: NULL Semantics & GDPR Privacy Erosion

### 11.1 Missing Value & NULL Semantics
In real-world ingestion pipelines, quasi-identifier fields may arrive with `NULL`, `None`, or empty values:
* **The Wildcard Attack Vector:** If `NULL` is treated as a wildcard ("matches any historical value"), an adversary could craft a malicious probe with all `NULL`s to query or leak general demographic density. Conversely, treating `NULL` as a universal match falsely inflates counts ($FN > 0$).
* **Explicit Missing Token (`<NULL>`):** Aegis treats `NULL` and `NaN` as a distinct, reserved categorical token (`<NULL>`). A record with `(age=30, zip=NULL)` matches *only* historical records with `(age=30, zip=NULL)`.
* **Mandatory Anchor Quasi-Identifiers:** Policies can designate non-nullable "Anchor Quasi-Identifiers" (e.g. `age`, `zip_code`). If an anchor attribute is missing, the record is immediately quarantined under `MissingAnchorQIError`, preventing low-entropy bypasses.

### 11.2 Deletions & GDPR Privacy Erosion
When records are purged from the database due to GDPR "Right to be Forgotten", CCPA data deletion requests, or upstream corrections:
* **Historical Count Depletion:** A historical cohort that previously satisfied $k = 5$ may drop to $c = 4$ after a record deletion. If unmonitored, the remaining 4 individuals in the production database become non-compliant singletons/sub-threshold clusters.
* **Dynamic $O(d)$ Trie Decrement (`retract_record`):** Aegis provides a retraction hook for database CDC delete triggers and `DELETE` events. The prefix trie traverses the quasi-identifier path in $O(d)$ time and decrements the leaf count.
* **Erosion Alerting (`ErosionWarning`):** If a deletion drops an existing cohort below $k$ ($c_{\text{surviving}} < k$), Aegis raises an `ErosionWarning` and logs the impacted quasi-identifier tuple to the audit ledger, alerting data stewards to either generalize or pseudonymize the remaining records.

### 11.3 Out-of-Vocabulary (OOV) Categorical Attributes
In streaming datasets, categorical quasi-identifiers (such as occupations, state codes, or hospital clinics) may present unseen domain values not observed in the historical baseline or catalog profiler:
* **Dedicated `<OOV>` Token with Safe Zero-Count Invariant:** Rather than throwing an unhandled exception or forcing dictionary re-indexing during high-speed ingestion, Aegis maps novel categorical strings to a reserved `<OOV>` categorical token.
* **Evaluation Semantics:** Historical frequency for any unseen token is strictly zero ($c_{\text{hist}}(\text{OOV}) \equiv 0$). Aegis evaluates the within-batch count $c_{\text{batch}}(\text{OOV})$. If $c_{\text{batch}} < k$, the record is routed to quarantine under the Fail-Closed invariant. If a batch naturally brings $k$ or more identical novel values ($c_{\text{batch}} \ge k$), it safely commits and dynamically registers into the trie.

### 11.4 Transactional Atomicity & Relational Foreign-Key Constraints
In relational enterprise workloads (e.g. Oracle, PostgreSQL), batches can contain interrelated records across parent and child tables (such as clinical encounters and associated lab observations, or orders and order items):
* **The Foreign Key Orphan Risk:** If a batch is split row-by-row, an approved child record might commit to production while its parent record is quarantined (or vice versa), violating database referential integrity constraints.
* **Dual Quarantine Strategy (`ROW_LEVEL_SPLIT` vs `ALL_OR_NOTHING`):**
  * `ROW_LEVEL_SPLIT` (Default): Evaluates each row independently; approved rows commit immediately while non-compliant rows divert to quarantine. Optimized for independent event streams and log feeds.
  * `ALL_OR_NOTHING`: If ANY row within a transaction batch fails $k$-anonymity admission gating, the entire batch is diverted to quarantine or rolled back atomically. Guarantees relational transaction integrity for ACID-compliant databases.

### 11.5 Canonical Quasi-Identifier Sanitization & Normalization
Weakly typed ingestion channels (e.g., CSV feeds or JSON webhooks) frequently exhibit representation drift across quasi-identifiers:
* **The Fragmentation Risk:** Inconsistent formatting (e.g., ZIP code `"02138"` arriving as numeric integer `2138`, or gender arriving as `"Male"` vs `"male"` vs `"MALE"`) causes records of the same true demographic cohort to map to disparate paths, artificially inflating singleton rates.
* **Pre-Gating Ingestion Sanitization:** Before Morton coordinate transformation or Trie traversal, Aegis applies canonical normalization:
  * String trimming (`strip()`) and uniform lowercase folding (`to_lowercase()`).
  * Fixed-width zero-padding for numeric strings according to policy rules (e.g., 5-digit ZIP codes: `pad_start(5, '0')`).
  * IEEE 754 floating-point sanitation (`NaN` mapped to `<NULL>`, infinities clamped to domain bounds).

---

## 12. Distributed Architecture, State Persistence & Telemetry

### 12.1 Multi-Node Deployment & State Synchronization
When write ingestion is horizontally scaled across multiple worker processes, microservices, or Spark executors:
* **Embedded Decentralized Architecture:** Each worker process embeds an in-process Aegis engine executing at sub-microsecond memory speed ($0.08\,\mu\text{s}$).
* **Mathematical Invariance Under Distribution:** Because historical frequency counts are monotonically non-decreasing, local evaluation against committed storage guarantees $FN = 0$ independently on every node. An unmasked singleton is never falsely admitted.
* **Asynchronous CDC Hydration:** Ingestion workers subscribe to database CDC streams or Delta Lake transaction log commits (`_delta_log/`) to periodically re-hydrate local trie leaf counts.
* **Cross-Worker Cohort Reconciliation:** If concurrent workers ingest sibling fragments of an unseen demographic tuple ($c_1 = 3, c_2 = 2$ with $k = 5$), both fragments are safely isolated to quarantine on ingestion; the automated quarantine drain reconciles and admits the combined cohort once committed to storage.

### 12.2 Asynchronous Sidecar Snapshotting & Atomic Compaction
To ensure $<10\text{ ms}$ cold starts without degrading write-path throughput:
* **Zero Disk I/O Write Path:** Admission decisions operate entirely against RAM; no synchronous disk writes or WAL flushes occur during batch evaluation.
* **Asynchronous Background Persistence Worker:** A dedicated background thread monitors engine state and serializes the binary snapshot (`bincode` / `rkyv`) upon meeting configurable triggers:
  * Elapsed interval: Every $T$ seconds (default: 60s).
  * Mutated record delta: After $N$ newly admitted records (default: 100,000 records).
  * Process lifecycle: Flushed synchronously upon graceful engine termination (`Drop` / `SIGTERM`).
* **Atomic Compaction:** Snapshots are written to a temporary sidecar (`snapshot.bin.tmp`) and swapped atomically using POSIX `rename()`, preventing corrupted snapshot states during ungraceful power loss.

### 12.3 Memory Safety Ceiling & Dead-Letter Spooling
To safeguard host stability under massive combinatorial demographic cardinality:
* **Configurable RAM Ceiling:** Administrators define a strict upper memory boundary for the in-memory trie (default: `--max-memory-mb 512`).
* **Fail-Closed Memory Defense:** If heap allocation approaches the configured safety ceiling:
  * Aegis refuses to instantiate novel trie paths.
  * Incoming batches containing unseen quasi-identifier tuples are diverted directly to the encrypted Emergency Dead-Letter Spool (`_aegis_emergency_spool/`).
  * Aegis emits a high-priority `MemoryPressureAlert` structured log and Prometheus alert.
  * Historical counts for pre-existing paths remain queryable, preventing global pipeline collapse while strictly preserving $FN = 0$.

### 12.4 Zero-Copy Apache Arrow C Data Interface
To achieve the benchmark target of $\ge 120,000\text{ records/second}$ with sub-microsecond evaluation across Python and Rust:
* **FFI PyCapsule Pointer Passing:** Batches flow across the Python/Rust boundary (`aegis-py`) via the Apache Arrow C Data Interface (`arrow-rs` / `pyarrow` C ABI).
* **Zero-Copy Memory Semantics:** Rust directly inspects the Arrow array buffers allocated by DuckDB, Polars, or PyArrow via raw memory pointers without copying bytes, extracting row tuples, or invoking Python interpreter object boxing.

### 12.5 Prometheus / OpenTelemetry Telemetry Exporter
For enterprise observability across production Kubernetes deployments:
* **Prometheus Metrics Endpoint:** Aegis provides a lightweight Prometheus-compatible metrics collector (and optional `/metrics` HTTP exporter):
  * `aegis_records_evaluated_total`: Total records processed counter.
  * `aegis_records_admitted_total`: Compliant records committed counter.
  * `aegis_records_quarantined_total`: Outlier singletons isolated counter.
  * `aegis_evaluation_duration_seconds`: Histogram of admission latency percentiles (p50, p90, p99, p99.9).
  * `aegis_stage1_knockout_ratio`: Ratio of records rejected via Stage 1 spatial void gate.
  * `aegis_trie_memory_bytes`: In-memory gauge tracking prefix trie RAM consumption.
* **In-Process Python/Rust Stats API:** Real-time metrics dictionary accessible programmatically via `engine.get_metrics()`.

---

## 13. Human-Engineered Code Standards

All code generated for Aegis must adhere to senior-software-engineer production standards:

1. **Zero AI Emojis & Icons:** Strictly NO robot emojis, sparkles, rocket ships, warning triangles, or decorative icons in code, logs, terminal outputs, or docstrings.
2. **Professional UNIX Logging:** Use standard Python and Rust `tracing` / `logging` with structured timestamps:
   ```
   [INFO] 2026-10-13 15:30:00 - Evaluated batch of 1,000 records in 42.1 us. 0 violations.
   [WARN] 2026-10-13 15:30:01 - Quarantined 1 record: singleton detected (observed_count=0, required=5).
   ```
3. **Clean Code Identifiers:** Use standard database and mathematical identifiers:
   * `quasi_identifiers`, `qi_columns`, `morton_code`, `prefix_trie`, `leaf_count`, `batch_size`, `admitted_rows`, `quarantined_rows`.
4. **Comprehensive Error Handling:** Explicit domain exceptions (`SingletonViolationError`, `BoundsDriftError`, `SchemaMismatchError`).
5. **No AI Buzzwords:** Eliminate words like "holistic", "seamless", "delve", "revolutionary", "supercharge", "cutting-edge". Use precise systems terminology.

---

## 14. Operational Command-Line Interface (`aegis.cli`)

Aegis provides a clean terminal CLI suite for automated pipeline checks and audits:

* **`aegis audit`**: Runs pre-commit batch or file audits:
  ```bash
  aegis audit --dataset data/patients_stream.parquet --quasi-ids age,zip,hours --k 5
  ```
* **`aegis benchmark`**: Profiles local latency, throughput, and memory:
  ```bash
  aegis benchmark --rows 1000000 --dimensions 4 --threads 4
  ```
* **`aegis inspect`**: Inspects quarantined records and analyzes outlier clusters:
  ```bash
  aegis inspect --table patients_quarantine --limit 20
  ```

---

## 15. Automated Test Suite Specification

The test suite must be implemented under `tests/` using `pytest`:

1. **`test_morton.py`**:
   * Verify bit interleaving and reverse coordinate reconstruction.
   * Verify interval sorting and $O(\log M)$ binary search accuracy.
2. **`test_prefix_trie.py`**:
   * Verify deterministic count retrieval at leaf depth.
   * Verify that non-existent paths return count 0 without raising key errors.
   * Verify memory usage reporting accuracy.
3. **`test_hybrid_engine.py`**:
   * Test Stage 1 negative space void gap knockout (candidate outside file bounds rejected in $<0.05\,\mu\text{s}$).
   * Test Stage 2 Cartesian spoof interception (empty coordinate falling inside 1D file interval is caught by Stage 2 trie).
4. **`test_duckdb_adapter.py`**:
   * End-to-end integration test: seed 55 baseline records, stream micro-batch with safe records and Margaret Holden outlier ($c=0$), verify safe records commit to `patients` and Margaret routes to `patients_quarantine` (testing both `AUGMENTED` and `JSON_BLOB` modes).
5. **`test_concurrency_staging.py`**:
   * Multi-threaded test: fire concurrent sub-threshold batches ($c=3$ on Thread 1, $c=2$ on Thread 2); verify staging coordinator allows them to combine and commit ($c=5 \ge k$) without dropping to quarantine.
6. **`test_drift_compliance.py`**:
   * High-throughput fuzzing: generate 10,000 synthetic singletons across multi-dimensional space; assert that zero singletons are admitted ($FN = 0$ invariant).

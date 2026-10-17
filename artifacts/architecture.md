# Aegis System Architecture

This document describes the architectural design, component structure, dual-index mechanism, write path execution, and recovery subsystems of Aegis per Section 5 of the Aegis Specification.

---

## 1. Architectural Overview

Aegis is a real-time admission gate and continuous $k$-anonymity enforcement engine. It operates inline between data ingestion pipelines and protected lakehouse or warehouse tables, ensuring that no data record is written that would form or join an equivalence class with fewer than $k$ distinct individuals.

```mermaid
flowchart LR
    subgraph Ingestion["Ingestion Pipelines"]
        SDK["Pipeline / Client SDK"]
    end
    subgraph Aegis["Aegis System"]
        CHK["Batch Checks & Scrub Verification"]
        NRM["Normalizer & Generalizer"]
        GATE["Decision Gate"]
        SP1["Stage 1: Spatial Void Gate"]
        TRIE["Stage 2: Prefix Trie Index"]
        CC["Commit Coordinator"]
        REC["Reconciler Thread"]
        SNP["Snapshotter Thread"]
        SPL["Emergency Spool"]
        MET["Prometheus Metrics"]
    end
    subgraph Storage["Storage Engine"]
        PT["Protected Table"]
        QS["Quarantine Store"]
        BND["Storage Statistics & Bounds"]
    end

    SDK --> CHK
    CHK --> NRM
    NRM --> GATE
    GATE --> SP1
    GATE --> TRIE
    BND --> SP1
    GATE --> CC
    CC --> PT
    CC --> QS
    CC --> TRIE
    REC --> QS
    REC --> CC
    TRIE --> SNP
    CC --> SPL
    GATE --> MET
```

### Split of Responsibilities

* **Rust Core (`aegis_core`)**:
  High-performance, memory-safe execution of core invariants. Implements batch validation, scrub verification regexes, deterministic normalization and generalization, the Stage 1 Morton spatial void filter, the Stage 2 prefix trie index, snapshot serialization, and authenticated AES-256-GCM spool encryption.
* **Python Layer (`aegis`)**:
  Orchestration, external interfaces, and platform integrations. Implements `AegisGate`, storage adapters (`DuckDBAdapter`, `MemoryAdapter`, `TwoPhaseAdapter`), background threads (`Snapshotter`, `Reconciler`), the automated policy profiler, CLI commands, and Prometheus metric exporters.

---

## 2. Dual-Index Architecture

To evaluate streaming batches with sub-millisecond latencies without reading historical data files, Aegis employs a tiered dual-index structure:

```mermaid
flowchart TD
    In["Candidate Class (count c)"] --> ShortCircuit{"c >= k?"}
    ShortCircuit -- Yes --> Admit["Admit (Short-Circuit)"]
    ShortCircuit -- No --> S1{"Stage 1 Spatial Void?"}
    S1 -- "Proves 0" --> Quarantine["Quarantine (BELOW_K)"]
    S1 -- "Inconclusive" --> S2["Stage 2 Trie Lookup"]
    S2 --> CheckK{"c_hist + c >= k?"}
    CheckK -- Yes --> Admit
    CheckK -- No --> Quarantine
```

### Stage 1: Spatial Void Gate (AEG-SPA)
- **Purpose**: Proves that no record in storage matches a candidate class ($c_{\text{hist}}(t) = 0$) using only file-level or row-group-level statistics, requiring zero historical row reads.
- **Mechanism**:
  1. Quasi-identifiers are partitioned into low-dimensional orthogonal cliques ($d \le 3$).
  2. Storage bounds `[min, max]` are mapped into normalized integer intervals.
  3. Morton space-filling curves (Z-order) index bounding boxes for rapid range intersection queries.
  4. If a candidate tuple falls outside the bounding boxes for any clique across all storage partitions, it is mathematically proven absent from the protected table.

### Stage 2: Prefix Trie Index (AEG-IDX)
- **Purpose**: In-memory frequency table maintaining exact counts for all active equivalence classes in durable storage.
- **Structure**: A prefix trie indexed by quasi-identifier columns in declared order. Inner nodes branch on attribute values; leaf nodes store exact subject counts (for `EVENT` models) or entity sets (for `ENTITY` models).
- **Properties**:
  - Memory-efficient representation: sharing of common prefixes.
  - Constant-time lookup proportional to dimensionality $d$, independent of total dataset row count.
  - Strict lower-bound invariant (I2): increments are applied only after storage commits are confirmed durable.

---

## 3. Decision Procedure (Normative Write Path)

Every incoming batch follows a strict, deterministic sequence of steps:

```mermaid
sequenceDiagram
    participant App as Client Pipeline
    participant Gate as AegisGate
    participant Eng as Engine (Rust)
    participant Store as Storage Adapter
    participant Spool as Emergency Spool

    App->>Gate: admit(batch, batch_id)
    Gate->>Eng: evaluate(batch)
    Note over Eng: Step A: Schema & Scrub Verification
    Note over Eng: Step B: Value Normalization
    Note over Eng: Step C: Row & Provenance Filtering
    Note over Eng: Step D: Value Generalization
    Note over Eng: Step E: Grouping & Class Aggregation
    Note over Eng: Step F: Short-Circuit, Stage 1, Stage 2
    Eng-->>Gate: EvaluationPlan (verdicts, class deltas)

    alt Commit Successful
        Gate->>Store: commit(admitted, quarantined, batch_id)
        Store-->>Gate: commit OK (new watermark)
        Gate->>Eng: apply(plan, new watermark)
        Gate-->>App: AdmissionResult (admitted, quarantined)
    else Storage Error (Non-Conflict)
        Gate->>Spool: write_batch(batch, ENGINE_FAULT)
        Gate-->>App: AdmissionResult (verdict=SPOOLED)
    end
```

1. **Step A (Batch Verification)**: Validates schema, confirms absence of unclassified columns, and tests token columns against sensitive pattern detectors (SSN, credit cards, emails). Violations reject the entire batch.
2. **Step B (Normalization)**: Maps values into canonical representations. Invalid values are flagged for quarantine.
3. **Step C (Row Filters)**: Applies opt-in burst limits and provenance checks.
4. **Step D (Generalization)**: Applies bucketization or rounding to compute exact class keys $g(r)$.
5. **Step E (Aggregation)**: Aggregates candidate rows within the batch into equivalence classes.
6. **Step F (Decision)**:
   - If candidate count $\ge k$: Short-circuit admit.
   - Else if Stage 1 proves absence: Quarantine (`BELOW_K`).
   - Else lookup Stage 2: If $c_{\text{hist}} + c \ge k$, admit; otherwise quarantine.
7. **Step G (Fixpoint Check)**: If batch mode is `ALL_OR_NOTHING` and any row is rejected, remaining rows are re-aggregated to prevent under-sized cohorts from slipping through.
8. **Step H (Commit)**: Admitted rows are written to the protected table; quarantined rows are written to the quarantine store.
9. **Step I (Advance)**: Storage watermark advances, Stage 2 increments are applied, and Stage 1 bounds are refreshed.

---

## 4. Background Services

### 4.1 Quarantine Reconciler
Rows quarantined due to `BELOW_K` are held in the quarantine store. As subsequent batches arrive, sibling rows in the same class accumulate.
- The background reconciler thread wakes periodically and checks whether candidate quarantined classes have reached $k$.
- When a class qualifies, the reconciler reads the quarantined rows, submits them through a deterministic release evaluation (`release-<sha256>`), and commits them to the protected table while deleting them from quarantine.

### 4.2 Snapshotter and State Recovery
- To maintain fast restart times without full table scans, the snapshotter thread periodically flushes the in-memory Stage 2 trie and watermark to disk.
- Snapshots are written using atomic two-phase write-and-rename (`.tmp` to final).
- On startup, the gate loads the latest valid snapshot and hydrates only changes committed after the snapshot watermark.
- If a snapshot is missing or corrupted, the gate enters **degraded mode**, safely admitting short-circuit classes and spooling unresolved classes until background rebuilding completes.

### 4.3 Emergency Spooler
- When transient storage faults or memory limits occur, incoming data is encrypted with AES-256-GCM and written to the emergency spool.
- Back-pressure is enforced via `limits.spool_max_mb`.
- Once healthy conditions resume, `aegis spool drain` re-evaluates spooled files in strict arrival order.

---

## 5. Integration Modes

* **M1 (SDK Write Path)**: Primary mode. The ingestion pipeline invokes `AegisGate.admit()` directly. Candidate rows are evaluated in-memory before reaching storage.
* **M2 (Iceberg REST Catalog Proxy)**: Intercepts commit requests, evaluating new data files before committing metadata snapshots.
* **M3 (Client Wrapper)**: Used with relational engines (e.g. Oracle), wrapping SQL inserts in transaction-scoped gate evaluations.
* **M5 (Operational Monitoring / Shadow Mode)**: Evaluates incoming streaming data against privacy policies without writing or modifying tables, generating audit reports and metric telemetry.

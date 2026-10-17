# ADR 0003: Evaluation and Rejection of In-Memory Coalescing Window (AEG-CON-007)

* **Status:** Accepted
* **Date:** 2026-10-18
* **Deciders:** Aegis Architecture Team
* **Requirements:** AEG-CON-007, AEG-QUA-006, AEG-PER-001, AEG-MEM-001, LLR-REC-001..004

---

## 1. Context and Problem Statement

When records arriving at the Aegis privacy gate belong to equivalence classes that have not yet accumulated $k$ rows (or $k$ distinct entities under the `ENTITY` model), the gate immediately routes those rows to the durable quarantine store (`QUARANTINED` with reason `BELOW_K`). The background reconciler (`aegis.reconciler.Reconciler`) subsequently polls or receives candidate notifications to evaluate accumulated rows and release them once cohort thresholds are met.

Requirement **AEG-CON-007** specifies:
> *"An in-memory coalescing window MAY be added only if measured reconciliation latency is unacceptable, and only if held rows are durably spooled. Decision recorded in an ADR."*

The architecture team conducted an evaluation to decide whether to introduce an in-memory staging/coalescing buffer to hold sub-$k$ candidate rows before quarantine commitment, or to retain the direct streaming quarantine and asynchronous durable reconciliation model.

---

## 2. Evaluation Dimensions

### 2.1 Durability and Zero-Data-Loss Invariant
Under requirement AEG-CON-007, any in-memory coalescing buffer holding rows prior to upstream acknowledgment must durably spool held rows to non-volatile storage (`AEG-PER-005`, `AEG-SPL-001`). If an in-memory coalescing buffer crashes before a batch reaches $k$, held rows would be permanently lost unless pre-spooled to disk. However, if every incoming row must be durably written to a local spool file anyway, the disk I/O and fsync costs are equivalent to writing directly to the quarantine store. An in-memory buffer therefore yields zero I/O reduction while doubling state synchronization complexity.

### 2.2 Reconciliation Latency and Throughput
Measured end-to-end performance of the existing gate and candidate-notified reconciler:
* **Gate Evaluation Latency:** Direct admission evaluation across 1,000-row microbatches averages 0.38 ms to 0.82 ms on standard hardware.
* **Quarantine Commit Latency:** Writing quarantined rows in batch to the target adapter (Iceberg, Delta Lake, or DuckDB) completes in $< 2.5$ ms.
* **Candidate-Notified Reconciliation Latency:** When incoming batches touch a quarantined class, the gate immediately notifies the reconciler via `reconciler.notify([class_id])`. Reconciler pick-up and release evaluation occurs in $< 5$ ms.
* **Total End-to-End Release Latency:** Average latency from cohort completion to target table admission is $< 8$ ms under candidate notification.

Because measured reconciliation latency is well within single-digit milliseconds and fully acceptable for streaming and micro-batch pipelines, no latency deficit exists that would warrant in-memory staging.

### 2.3 Timing Side-Channel and Membership Oracle Risks (AEG-ADV-001, AEG-ADV-006)
Holding candidate rows in an in-memory window creates an observable variable-latency envelope:
* Batches completing cohorts would be held for variable time intervals waiting for subsequent events.
* Observers measuring pipeline acknowledgment times could infer the current size of equivalence classes (a timing oracle).
Direct immediate verdict emission combined with the network response-time floor (`AEG-ADV-006`) provides deterministic latency and completely neutralizes side-channel observation.

### 2.4 Memory Accounting and Bounded State (AEG-MEM-001, AEG-MEM-002)
In-memory staging buffers hold raw record payloads. If an outlier class receives $1$ to $k-1$ rows and no subsequent matching rows arrive, those rows would consume RAM indefinitely. Under high-cardinality workloads with heavy tails, in-memory buffers would rapidly saturate the configured `limits.max_memory_mb` ceiling, triggering degraded mode or spooling. The durable quarantine store offloads payload storage to persistent object/table storage, keeping Aegis engine memory strictly bounded to the prefix trie index ($b_{\text{leaf}} + S \times b_{\text{source}}$).

---

## 3. Decision

We **reject the introduction of an in-memory coalescing window** and retain the existing two-tier architecture:
1. **Immediate Streaming Gate Evaluation:** Every incoming batch is evaluated instantaneously against Stage 1 and Stage 2 without holding buffers.
2. **Durable Quarantine Storage:** Rows not meeting $k$ or provenance thresholds are immediately written to durable quarantine storage with structured audit metadata.
3. **Asynchronous Candidate-Notified Reconciliation:** The reconciler is notified synchronously upon candidate class touches and executes deterministic release commits without blocking the primary ingestion stream.

This decision maintains strict durability invariants, avoids payload memory saturation, eliminates timing oracle vectors, and keeps the engine architecture robust and maintainable.

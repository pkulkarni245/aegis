# Aegis: System Requirements Specification

| Field | Value |
| :--- | :--- |
| Document version | 3.0.0 |
| Status | Final specification for implementation. Supersedes 2.3.0 and all earlier drafts. |
| Classification | Engineering design and implementation specification |
| Companion document | `IMPLEMENTATION_REQUIREMENTS.md` (low-level requirements for implementers) |
| Target repository | `/home/pavan/aegis` (GitHub repository of the same name), MIT License |
| Research lineage | `privacy_drift` Milestones 1-3, `demo/THEORETICAL_FOUNDATIONS_HANDOUT.md`, `demo/PRESENTATION_THEORY_AND_SCRIPT.md` |
| Date | 2026-10-16 |

**Revision note (3.0.0):** incorporates findings from the critical evaluation of 2026-10-16: Stage 1 bounds ingestion normalizes and generalizes storage-native bounds ($g(\min), g(\max)$) ensuring soundness on baseline pre-existing tables; clarification of masked quasi-identifiers column classification rule; explicit float `-0.0` canonicalization; watermark propagation on commit retry; and entity multi-row count tracking in deltas. Stage 1 per clique with filter-and-refine; Stage 2 trie authoritative; identifiers declared by stored form and verified; generalization opt-in with write-through; operational databases monitored in `SHADOW` mode only; MIT license.

---

## 0. How to Read This Document

### 0.1 Conventions
* The key words MUST, MUST NOT, SHOULD, SHOULD NOT and MAY are used as defined in RFC 2119.
* Every normative requirement has an identifier `AEG-<AREA>-<NNN>`, a delivery phase (`P0`, `P1`, `P2`, see Section 11) and an acceptance criterion. A requirement is done only when its acceptance criterion passes in CI.
* Text outside requirement tables is explanatory. If explanatory text and a requirement disagree, the requirement wins.
* Numbers marked *provisional* are planning targets that MUST be confirmed or revised by the P0 benchmark (Section 10.4). They are not acceptance gates until confirmed.
* Implementation detail (types, algorithms, file layouts, task order) lives in `IMPLEMENTATION_REQUIREMENTS.md`. If the two documents disagree, this document wins and the discrepancy MUST be reported.

### 0.2 What Changed from 2.3.0
Version 2.3.0 captured the right product intent but made claims its own design could not keep. The headline change in 3.0.0 is that the zero-false-negative guarantee is now stated with explicit preconditions (Section 4), and every feature is checked against them.

| Area | 2.3.0 | 3.0.0 |
| :--- | :--- | :--- |
| Core architecture | Spatial gate followed by trie | Kept and named: dual-phase spatial-trie. Stage 2 (prefix trie, exact counts) is authoritative. Stage 1 (spatial void gate) has defined roles: fast-path skip, degraded-mode gating, consistency cross-check. |
| Stage 1 geometry | Full-dimensional Morton intervals | Per-clique (at most 3 QIs) Morton filter followed by exact box refinement, over storage-native file or row-group bounds |
| Guarantee | "FN = 0 under all conditions" | Admission safety (I1) under stated preconditions, plus separate erosion monitoring (I3) for deletions |
| Counting unit | Rows | Per table: `ENTITY` (distinct pseudonymous subjects, proposed when a keyed subject token exists) or `EVENT` (rows, requires steward attestation) |
| Stored values | Raw values stored, binned values checked | Generalization is opt-in; when used, generalized values are what gets written (write-through) |
| Out-of-vocabulary values | All novel values share one `<OOV>` counter | Novel values counted by exact value |
| Concurrency | 50 ms in-memory staging buffer | Watermark-based evaluation plus continuous durable reconciliation |
| Deletions | Monotonicity claimed despite deletes | Decrement-first protocol; `STRICT` or `EVENTUAL` consistency declared |
| Enforcement | Implicit | Explicit enforcement points per integration mode, with bypass controls |
| Subspace cliques | Separate sub-tries replace the full index above d = 6 | Cliques are used by Stage 1 to prove zeros; the full-dimensional trie is always required to admit |
| Direct identifiers | Excluded with a warning, committed in clear | Declared by stored form (removed, keyed token, masked, unkeyed hash, raw). Aegis never scrubs. Raw and unkeyed-hash forms are refused in `ENFORCE`. Each batch is checked for raw-looking values. |
| Performance and memory | Contradictory absolute numbers | Measured baseline plus provisional targets and a benchmark protocol |
| Rollout | Enforcement only | `SHADOW` mode first, then `ENFORCE`. Operational databases: `SHADOW` monitoring only. |
| Iceberg | Dropped | Restored as a catalog-commit proxy (the original prototype's integration) |

Section 12 lists every decision and its status.

---

## 1. Problem, Context and Scope

### 1.1 Privacy Drift
Organizations audit historical datasets for k-anonymity before releasing them for secondary use (analytics, research, data sharing). The quasi-identifier columns of every released record must be shared by at least k records, so the record cannot be singled out by linking it with outside data such as voter rolls or credit headers.

Streaming and incremental loads break this property after the audit. A micro-batch can contain a record with a combination that has never been seen before. The project's running example is Margaret Holden, `(age 88, hours_per_week 99, zip 02138)`, who arrives with a historical count of zero. Once her row is committed to the released table, she is exposed, and the earlier audit no longer describes the table. This is called **privacy drift**.

Lakehouse tables (Iceberg, Delta Lake, Hudi) make this worse because they store raw rows for downstream SQL and ML. There is no aggregation barrier, unlike dashboard products such as GA4 where sketch noise only shifts a summary number. The admission decision is binary: either the row becomes part of the released table or it does not.

Released tables normally do not contain raw direct identifiers (names, SSNs, emails). Real databases keep them in scrubbed form: removed, replaced by keyed tokens, or masked. Aegis is concerned with the quasi-identifiers that remain after scrubbing, and verifies that the scrubbing it is told about actually holds.

### 1.2 Why Existing Approaches Are Insufficient
The research phase (see `demo/THEORETICAL_FOUNDATIONS_HANDOUT.md`) evaluated the obvious options:

| Approach | Outcome | Reason |
| :--- | :--- | :--- |
| Full table scan (`GROUP BY` over history) | Exact, too slow at commit time | Reads every historical file. On the 2.37M-row NYC TLC baseline the prototype measured 3,207.62 ms per audit of a 592,925-row stream on local disk. Remote object storage is slower. |
| Bloom and Cuckoo filters | Unsafe | A membership false positive becomes a compliance false negative: an unseen tuple is reported as present (handout Theorem 1). |
| HyperLogLog++ / Theta sketches | Unsafe | They estimate cardinality, not per-tuple frequency. HLL++ cardinality noise is about 19,270 records at 2.37M rows. A Theta-sketch collision is about 579 records. Both are far above k = 5. |
| Count-Min sketch (per-tuple frequency) | Unsafe | Its error is one-sided overestimation, which is exactly the direction that admits unsafe rows. |
| Fréchet-Hoeffding copula lower bounds | Useless | For realistic quasi-identifiers the bound collapses to zero, so every batch is rejected (Theorem 2). |
| Mondrian partitioning | Not incremental | Static partitions cannot absorb appends without re-partitioning and rewriting history. |
| 1-D Morton (Z-order) file bounds alone | Partial | Sound for tuples in gaps between file intervals (Theorem 3). In 4+ dimensions intervals are almost entirely empty space (Theorem 4, "Cartesian spoof"), so most queries stay unresolved. |
| Indexed or materialized count table inside the database | Valid on some engines | Exact and reasonably fast on relational engines with composite indexes. Not available on lakehouse tables, adds load to the database, and has to be built separately on every engine. Aegis is benchmarked against it (Section 10.4). |

### 1.3 What Aegis Is
Aegis productionizes the Milestone 3 **dual-phase spatial-trie** design. It is a Rust core with Python bindings, placed where data is admitted into a released table. Before rows become visible in the protected table, it decides which rows keep that table k-anonymous, and routes the rest to quarantine.

* **Stage 1, spatial void gate.** Using only file or row-group statistics that the storage engine already records, Stage 1 proves that certain quasi-identifier combinations have no historical records. It groups QIs into low-dimensional cliques, searches Morton-ordered intervals of the file boxes, and confirms with exact box containment.
* **Stage 2, prefix trie.** An exact, in-memory, incrementally maintained count of every historical equivalence class, organized as a prefix trie over QI levels ordered by ascending cardinality. Stage 2 is authoritative: every admission depends on it, either directly or through the in-batch short-circuit.

Stage 1 never decides on its own. It supplies proven zeros: to skip trie lookups (fast path), to keep making safe decisions while the trie is unavailable (degraded mode), and to detect a corrupted trie (consistency cross-check).

### 1.4 Scope
Aegis enforces on **publication-boundary tables**: tables whose contents are made available for secondary use and must stay k-anonymous over a declared set of quasi-identifiers.

| In scope | Out of scope |
| :--- | :--- |
| Enforcement on analytical lakehouse tables (DuckDB, Delta Lake, Apache Iceberg) fed by batch or streaming ingestion | Enforcement on the primary write path of operational systems of record (for example a hospital EHR's clinical tables) |
| Enforcement on research and analytics schemas in relational databases (for example an Oracle research schema loaded from an EHR) | Scrubbing, tokenizing or masking direct identifiers. Aegis verifies declared forms; it does not produce them. |
| Enforcement on data-sharing extracts, and offline audits of files before release | Choosing generalization levels automatically. Generalization is opt-in and steward-declared. |
| `SHADOW` monitoring of operational databases: report how many new records would be identifying, never block or quarantine (P1) | Differential privacy, l-diversity and t-closeness enforcement (Section 3.4) |
| | Protection against adversaries who can read the upstream source system or the quarantine store |

Rationale: quarantining a clinical record in an operational system would interfere with care, operational tables must hold exact values and identifiers, and the law does not require them to be k-anonymous. The released copy is where k-anonymity is required.

### 1.5 Goals and Non-Goals
**Goals**
1. Never admit a row that leaves its equivalence class below k at the evaluated table version (I1, Section 4).
2. Keep historical data files off the hot path: no reads of historical data during admission.
3. Be faster than scanning history by a wide margin at every batch size, and cheap enough per record for streaming ingestion.
4. Plug into several storage engines through one adapter contract and one decision core.
5. Make every decision auditable and every artifact Aegis writes safe to store.

**Non-goals**
1. Making a non-compliant historical baseline compliant. Aegis reports baseline violations; data stewards fix them.
2. Guaranteeing k-anonymity across joins of separately protected tables (Section 3.4).
3. Defending against all inference attacks. k-anonymity has known limits (Section 3.4).

---

## 2. Glossary

| Term | Meaning |
| :--- | :--- |
| Quasi-identifier (QI) | A column that, combined with others, can single out a subject through linkage (for example age, ZIP code, sex). |
| Direct identifier | A column that identifies a subject on its own (name, SSN, MRN, email, phone). |
| Identifier form | How a direct identifier is stored: `REMOVED`, `KEYED_TOKEN`, `MASKED`, `UNKEYED_HASH`, `RAW` (Section 6.4). |
| Generalization | A deterministic, policy-declared mapping from a raw QI value to a coarser value (age to a 5-year band, ZIP to a 3-digit prefix, date to month). Opt-in per column. Identity when not declared. |
| Class key, class `t` | The tuple of normalized (and, where declared, generalized) QI values of a row. Rows with the same class key form one equivalence class. |
| Subject model | What is counted. `ENTITY`: rows carry a pseudonymous `entity_key`, and a class counts distinct entities. `EVENT`: each row counts once. |
| `c_hist(t)` | Count of subjects in class `t` in the protected table at watermark `W`. |
| `c_adm(t)` | Count of subjects in class `t` among the rows of the current batch that are about to be admitted. |
| Watermark `W` | The storage version an index state corresponds to (Delta table version, Iceberg snapshot id, Oracle SCN, Aegis version counter for DuckDB). |
| Stage 1 | The spatial void gate: proves `c_hist(t) = 0` from storage-native bounds. |
| Stage 2 | The prefix trie: exact `c_hist(t)`. |
| Clique | A set of at most 3 QIs used together by Stage 1. |
| File box | The per-column `[min, max]` ranges recorded for one data file or row group. |
| Degraded mode | Gate operation while Stage 2 cannot answer authoritatively (cold start, rebuild, corruption, policy cut-over). |
| Protected table | The publication-boundary table guarded by Aegis. |
| Quarantine store | A separate, access-restricted store for rows held back by the gate. |
| Emergency spool | An encrypted, durable buffer for batches that could not be evaluated because of a fault. |
| Enforcement point | The component through which all writes to a protected table must pass (Section 5.2). |
| Erosion | A class dropping below k after admission because rows were deleted. |
| Steward | The person or role who approves policies and handles quarantine and erosion. |

---

## 3. Threat Model and Assumptions

### 3.1 Assets
1. Subjects' identities in protected tables.
2. Rows held in quarantine and the emergency spool. These are the most re-identifiable rows Aegis handles.
3. Aegis's own state: trie snapshots (a full frequency table of QI combinations), audit ledger, logs and metrics.

### 3.2 Adversaries and Failure Sources

| ID | Adversary or failure | Capability | Primary control |
| :--- | :--- | :--- | :--- |
| ADV-1 | External linker | Reads the protected table and holds auxiliary data | Invariant I1 |
| ADV-2 | Malicious or compromised data provider | Injects records, for example k-1 decoys matching a target (cohort stuffing) | Provenance controls (AEG-ADV-003..005), opt-in |
| ADV-3 | Verdict observer | Submits records and observes admit or quarantine outcomes, or their timing | Verdict access control (AEG-ADV-001), response-time floor (AEG-ADV-006) |
| ADV-4 | Insider with database write access | Alters quarantine contents or the audit trail | Signed, externally anchored ledger (AEG-AUD) |
| ADV-5 | Writer that bypasses the gate | Writes to the protected table directly | Enforcement point plus storage grants (AEG-ENF) |
| FAIL-1 | Upstream scrubbing failure | A pipeline bug sends raw identifiers in a column declared as scrubbed | Scrub verification (AEG-PII-004..006) |

Out of scope: adversaries with access to the upstream source data, the quarantine store or the host's memory; denial of service by flooding.

### 3.3 Assumptions
* **AS-1.** Every write to a protected table goes through an Aegis enforcement point, backed by storage permissions (AEG-ENF-001).
* **AS-2.** A steward approves the policy. Automated profiling only proposes it.
* **AS-3.** Direct identifiers are scrubbed upstream, and their stored form is declared truthfully. Aegis checks formats and raw-looking values; it cannot prove that a token was produced with a secret key. The declaration is recorded with who attested it (AEG-PII-002).
* **AS-4.** For `ENTITY` tables, the subject token is stable per subject.
* **AS-5.** The storage engine provides a monotonically increasing version or commit sequence usable as a watermark.

### 3.4 Known Limits of k-Anonymity (Stated, Not Solved)
* **Homogeneity and background knowledge:** a k-anonymous class whose sensitive values are all the same still discloses them. l-diversity is out of scope for v3; the trie design keeps room for per-class sensitive-value counts at leaves, to be revisited after P1.
* **Composition:** two separately k-anonymous releases, or two protected tables sharing a join key, can isolate a subject when combined. Aegis guarantees I1 per protected table only.
* **The n-1 attack:** an adversary who controls k-1 records of a class can isolate the remaining subject. Provenance controls reduce this risk but do not remove it.

---

## 4. Correctness Model

This section is the core of the specification. Every other section MUST be consistent with it.

### 4.1 Notation
* `Q = (q_1, ..., q_d)` are the policy's QI columns. `g(r)` is the class key of row `r`: QI values normalized (Section 6.5) and then generalized where declared.
* `D_W` is the content of the protected table at watermark `W`.
* `c_hist^W(t)` is the number of subjects in `D_W` with class key `t`: distinct `entity_key`s for `ENTITY`, rows for `EVENT`.
* For a batch `B`, `A ⊆ B` is the set of rows the gate admits, and `c_adm(t)` counts subjects of `A` in class `t`. Under `ENTITY`, an entity already present in class `t` of `D_W` adds nothing to the class total.

### 4.2 Invariant I1: Admission Safety
For every batch `B` evaluated at watermark `W` and committed as the next version after `W` (or re-validated per AEG-CON-004):

```
for every class t with at least one row in A:   c_hist^W(t) + c_adm(t) >= k
```

The class total is computed over the **admitted** set `A`, after every per-row filter has run, not over the incoming batch `B` (Section 4.5). The values counted are the values written to storage (precondition PC-3).

### 4.3 Preconditions of I1
I1 holds only while all of the following hold. Aegis MUST either enforce each precondition or refuse to run in `ENFORCE` mode when it cannot verify one.

| ID | Precondition | Enforced by |
| :--- | :--- | :--- |
| PC-1 | All writes to the protected table pass through an enforcement point. | AEG-ENF-001..003 |
| PC-2 | Stage 2 never overestimates: at every moment its count for any class is less than or equal to the true count in storage at the trie's watermark. | AEG-CON-002, AEG-DEL-001 |
| PC-3 | Values written to storage are exactly the values that were evaluated (normalized, and generalized where declared). | AEG-NRM-006 |
| PC-4 | Normalization and generalization are deterministic and identical across baseline load, change hydration and evaluation. | AEG-NRM-001, AEG-NRM-007, AEG-SCH-003 |
| PC-5 | Trie, snapshot and batch all use the same policy version and schema signature. | AEG-POL-007, AEG-SCH-003 |
| PC-6 | Class keys are exact. No lossy hashing, shared placeholder tokens or fingerprints may merge distinct QI values. (Entity identifiers MAY be hashed to 128 bits, because a collision merges two entities and can only lower counts.) | AEG-IDX-002, AEG-NRM-008, AEG-IDX-004 |
| PC-7 | Stage 1 bounds over-cover: every row of storage version `W` lies inside the bounds used at `W`. Bounds may be wider than the data, never narrower. When loading storage bounds for a column with a normalization or generalization rule `g`, bounds are transformed: `min' = g(min)`, `max' = g(max)`. Monotonicity of `g` ensures over-coverage holds even for baseline tables loaded before write-through. | AEG-SPA-004, AEG-SPA-005, AEG-SPA-006 |

### 4.4 Invariants I2, I3 and I4
* **I2: Trie lower bound.** At all times, `trie_count(t) <= c_hist^W(t)` for the trie's watermark `W`. Increments are applied only after the storage commit is durable. Decrements are applied before the deletion is committed (decrement-first). A failure in either window leaves the trie too low, which is safe.
* **I3: Erosion monitoring.** Deletions after admission can push a class below k. That is not an admission failure, and I1 does not cover it. Aegis MUST detect every such event within the configured detection bound and report it (AEG-DEL-003). Remediation is the steward's decision.
* **I4: Fail closed.** If a row's verdict cannot be computed under PC-1..PC-7, the row is not written to the protected table. It goes to quarantine when the cause is the row itself, or to the emergency spool when the cause is a fault. A batch that fails a batch-level check is refused and nothing is written.

### 4.5 Decision Procedure (Normative Order)
For each batch, the gate MUST run these steps in this order:

```
Step A  Batch checks     Schema check (missing QI, unclassified columns), identifier-form check,
                         scrub verification (Section 6.4). Any failure refuses the whole batch;
                         nothing is written anywhere.
Step B  Normalize        Canonicalize QI values (Section 6.5). Rows that fail validation are
                         quarantined with a reason code. Rows missing an anchor QI are quarantined.
Step C  Row filters      Apply provenance and burst controls if enabled (Section 6.17).
                         Rows removed here leave the candidate set.
Step D  Generalize       Compute class key g(r) for each remaining row (identity where no rule).
Step E  Aggregate        Group remaining rows by class key; compute candidate counts per class
                         (distinct entities or rows, per subject model).
Step F  Decide           For each class t:
                           1. if candidate_count(t) >= k                  -> admit (short-circuit)
                           2. else if Stage 1 proves c_hist(t) = 0         -> quarantine
                           3. else read c_hist(t) from Stage 2 at watermark W
                                if c_hist(t) + candidate_count(t) >= k     -> admit
                                else                                       -> quarantine
                         In degraded mode, step 3 is unavailable: classes not resolved by
                         steps 1-2 are spooled.
                         Consistency cross-check: when Stage 1 proves zero for a class and a
                         Stage 2 count is also available (sampled or always, per configuration),
                         a non-zero Stage 2 count is an index inconsistency: the batch is spooled,
                         the gate enters degraded mode, and a rebuild starts.
Step G  Fixpoint check   If any later step removes rows from an admitted class (ALL_OR_NOTHING
                         handling, a commit-time conflict), recompute Steps E-F for the affected
                         classes over the remaining rows.
Step H  Commit           Write admitted rows and quarantined rows (Section 6.11).
Step I  Advance          After the storage commit is durable, apply increments to Stage 2 and
                         stamp it with the new watermark. Refresh Stage 1 bounds for the new
                         storage version.
```

### 4.6 Supporting Results
* **Short-circuit.** If `candidate_count(t) >= k` then `c_hist(t) + candidate_count(t) >= k`, because `c_hist >= 0`. Such classes need neither stage. This holds only when the counts are taken over the final admitted set (Step G). Because it uses no historical state, it is also valid in degraded mode.
* **Stage 1 soundness (Theorem 3 with refinement).** Let `S` be a clique and `x = π_S(g(r))`. Storage bounds `[min, max]` are mapped through normalization and generalization to `[g(min), g(max)]`. Since every supported generalization function `g` is monotonic non-decreasing, any row `r` in file `f` satisfies `π_S(g(r)) ∈ [g(min_f), g(max_f)]`. If, for every file `f` of version `W`, `x` lies outside the box of `f` projected onto `S`, then no row of `D_W` matches `x` on `S`. By PC-7 this holds even when bounds are wider than the data. The Morton filter only selects which file boxes to test exactly. Since Morton encoding is monotone in each coordinate, a point inside a box always has a Morton code inside the box's corner interval, so the filter cannot skip a box that contains the point.
* **Subspace monotonicity (Theorem 5, corrected).** For any `S ⊆ Q`, every row matching `t` on `Q` also matches it on `S`. So `c_hist,Q(t) <= c_hist,S(π_S(t))`. A proven zero on any clique therefore proves `c_hist,Q(t) = 0`. Clique-level information can prove zeros. It can never prove that a row may be admitted.

### 4.7 What Aegis Does Not Guarantee
* Erosion caused by deletions after admission (I3 monitors it, I1 does not prevent it).
* Compliance of rows that were in the table before Aegis was introduced. They are reported (AEG-PER-006) but not changed.
* That declared keyed tokens were actually produced with a secret key (AS-3).
* Anything while a precondition is violated, for example writers that bypass the gate. AEG-ENF-004 detects such drift after the fact.

---

## 5. Architecture

### 5.1 Components

```mermaid
flowchart LR
    subgraph Ingestion["Writers"]
        SDK["Pipeline / SDK caller"]
        ICE["Iceberg client (Spark, Trino)"]
    end
    subgraph Aegis["Aegis"]
        POL["Policy and schema signature"]
        CHK["Batch checks and scrub verification"]
        NRM["Normalizer and generalizer"]
        GATE["Gate: decision procedure"]
        SP1["Stage 1: spatial void gate"]
        TRIE["Stage 2: prefix trie"]
        CC["Commit coordinator"]
        REC["Reconciler"]
        LED["Audit ledger"]
        SNP["Snapshotter"]
        SPL["Emergency spool"]
        MET["Metrics"]
    end
    subgraph Storage["Storage"]
        PT["Protected table"]
        BND["File / row-group statistics"]
        QS["Quarantine store"]
    end
    SDK --> CHK
    ICE --> CC
    POL --> CHK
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
    CC --> LED
    TRIE --> SNP
    CC --> SPL
    GATE --> MET
```

Split of responsibilities: all decision logic, normalization, Stage 1, Stage 2, reconciliation logic, snapshots and spool encryption live in the Rust core. Storage adapters, the profiler, the CLI and the orchestration of evaluate, commit and advance live in the Python package.

### 5.2 Integration Modes and Enforcement Points

| Mode | Phase | How rows reach Aegis | Verdict granularity | Bypass control | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **M1: SDK write path** | P0 | The pipeline calls `AegisGate.admit(batch)` instead of writing directly | Row-level (`ROW_LEVEL_SPLIT`) or batch (`ALL_OR_NOTHING`) | Only the Aegis service identity holds write permission on the protected table | Primary mode. Candidate rows never reach the protected table before the verdict. |
| **M2: Iceberg REST catalog proxy** | P1 | The proxy intercepts `CommitTableRequest`, reads the QI columns of newly added data files only, and evaluates them | Whole commit (all-or-nothing) | With a REST catalog, the catalog is the only way to make files visible in a snapshot | Restores the original prototype's integration. Rejected commits get HTTP 400, never 409, because 409 makes clients retry indefinitely. Candidate files already exist in object storage, so the staging prefix MUST be access-restricted and rejected files removed (AEG-ADP-022). |
| **M3: Oracle client wrapper** | P1 | `python-oracledb` adapter performs evaluation and the insert into a research or analytics schema | Row-level or batch | Application roles have no INSERT grant on the protected table; only the Aegis account does | Stage 1 unavailable (no general per-segment bounds); Stage 2 only. |
| **M4: Oracle in-database callout** | P2 | PL/SQL `extproc` (19c) or MLE (21c+) calls the C ABI | Statement-level (compound trigger collects rows) | Trigger on the protected table | Feasibility spike required. `extproc` runs in a separate agent process, so the trie is loaded read-only from a snapshot and must be refreshed. Per-call overhead is tens of microseconds. |
| **M5: Operational monitoring** | P1 | Aegis reads new rows of an operational table incrementally (by a declared monotonic column) and evaluates them | Report only | Not applicable: Aegis never writes | `SHADOW` only. `ENFORCE` MUST be refused. Raw identifier forms are permitted because Aegis ignores those columns and writes nothing. |

### 5.3 Write Path in Mode M1

```mermaid
sequenceDiagram
    participant P as Pipeline
    participant G as AegisGate (Python)
    participant E as Engine (Rust)
    participant S as Storage adapter
    participant L as Ledger
    P->>G: admit(batch as Arrow)
    G->>E: evaluate(batch)
    E->>E: batch checks, normalize, filter, generalize, aggregate
    E->>E: short-circuit, Stage 1, Stage 2 at watermark W
    E-->>G: evaluation plan (row verdicts, class deltas, W)
    G->>S: commit(admitted, quarantined, batch_id, expected_watermark=W)
    S-->>G: new watermark W2 (or conflict)
    G->>E: apply(plan, W2) and refresh Stage 1 bounds
    G->>L: append decision entry
    G-->>P: AdmissionResult
```

### 5.4 Deployment Topologies

| Topology | Description | Guarantee notes |
| :--- | :--- | :--- |
| T1: Single gate | One process owns the trie for a protected table. | Full I1 for appends and `STRICT` deletions. |
| T2: Embedded workers with change hydration | Each worker embeds its own trie and refreshes counts from the storage change feed (Delta log, Iceberg snapshots, Oracle audit columns). Split cohorts are resolved by reconciliation. | For appends, a lagging trie only underestimates, so I1 holds. For deletions, `EVENTUAL` applies unless one deletion authority is designated (AEG-DEL-002). |
| T3: Distributed engines (Spark, Ray), P2 | The trie snapshot and Stage 1 bounds are broadcast read-only to executors. Executors compute per-partition class counts. The driver merges per-class counts before deciding. | Deciding per partition without the driver merge is allowed but over-quarantines classes split across partitions. Stage 1 bounds are small, so executors can apply Stage 1 before shipping counts. |

---

## 6. Functional Requirements

Each table lists: identifier, phase, requirement, acceptance criterion (AC).

### 6.1 Enforcement Points (AEG-ENF)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-ENF-001 | P0 | `ENFORCE` mode MUST be bound to a declared integration mode (Section 5.2). At startup, adapters that can inspect permissions (Oracle; Delta and Iceberg when credentials allow) MUST report any principal other than the Aegis identity holding INSERT, UPDATE, DELETE or commit rights on the protected table. With `strict_enforcement: true`, Aegis MUST refuse to start in `ENFORCE` mode when such a principal exists. | Oracle adapter test with an extra grantee: startup emits `EnforcementPointWarning`; with strict mode it raises `EnforcementPointError`. |
| AEG-ENF-002 | P0 | Every commit made by Aegis MUST carry `batch_id`, `policy_hash` and Aegis version in engine-native commit metadata (Delta `commitInfo` user metadata, Iceberg snapshot summary, an `_aegis_batch_id` column plus the Aegis batch table for DuckDB and Oracle). | Read back commit metadata in each adapter's integration test. |
| AEG-ENF-003 | P1 | Change hydration MUST flag commits without Aegis metadata as foreign writes (`ForeignWriteDetected` metric and ledger entry). Their rows are counted, because they exist, and run through erosion and compliance checks. | Test: a foreign append to a Delta table is detected and reported within one hydration cycle. |
| AEG-ENF-004 | P1 | `aegis verify-index` MUST recompute class counts from storage (scheduled, off the hot path) and compare them with Stage 2. If Stage 2 overcounts any class, those classes MUST be failed closed (spooled) until the trie is rebuilt. | Test: an injected foreign delete causes an overcount, which is detected; affected classes are spooled. |

### 6.2 Operating Modes (AEG-MODE)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-MODE-001 | P0 | Aegis MUST support `SHADOW` and `ENFORCE` modes. `SHADOW` runs the full decision procedure and records verdicts, but writes every row as if Aegis were absent and quarantines nothing. `ENFORCE` applies verdicts. | Same input in both modes produces identical verdict records. Protected-table contents differ only in `ENFORCE`. |
| AEG-MODE-002 | P0 | `aegis shadow-report` MUST report projected quarantine rate overall, per QI, per reason code, and the classes contributing most quarantined rows (class shown only to authorized users). | Report generated for the NYC TLC replay (Appendix A), where the expected quarantine rate is about 43%. |
| AEG-MODE-003 | P0 | Because generalization is opt-in, the shadow report and the profiler report MUST show, for each QI, the projected quarantine rate under one-step-coarser generalization (for example 5-year age bands, 3-digit ZIP, month instead of day). These are suggestions only and MUST NOT be written into the policy automatically. | Report lists alternatives with recomputed rates; policy unchanged. |
| AEG-MODE-004 | P0 | Switching a policy to `ENFORCE` MUST require `enforcement.approved_by` and `enforcement.approved_at` in the policy. | Validation rejects `ENFORCE` without approval fields. |
| AEG-MODE-005 | P1 | Operational monitoring (mode M5) MUST run in `SHADOW` only; a policy combining M5 with `ENFORCE` MUST be rejected. Aegis writes nothing to the monitored database in M5. | Validation test; integration test confirms no writes. |

Rationale: in the Milestone 3 NYC TLC run, 257,116 of 592,925 candidate rows (43.4%) violated k = 5 without generalization. A gate switched straight to enforcement would quarantine close to half the stream.

### 6.3 Policy (AEG-POL)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-POL-001 | P0 | Policies MUST be JSON or YAML documents validated against the published JSON Schema `schemas/aegis-policy.schema.json`. Unknown keys MUST be rejected. | Schema tests with valid and invalid fixtures. |
| AEG-POL-002 | P0 | Required fields: `policy_version` (semver), `status` (`draft` or `approved`), table identifier, integration mode, `k` (integer >= 2; warn below 5), `subject_model`, ordered `quasi_identifiers` with type and normalization (generalization optional), `mode`, and a classification for every column of the table (every column classified exactly once, except that a column declared under `identifiers` with `form: MASKED` and `masked_handling: QUASI_IDENTIFIER` MUST also be declared in `quasi_identifiers`). | Missing or invalid field causes a validation error naming the field. `k = 1` is rejected. |
| AEG-POL-003 | P0 | `subject_model: ENTITY` requires `entity_key` naming a `KEYED_TOKEN` identifier column marked `subject: true`. `subject_model: EVENT` requires `event_attestation` (`attested_by`, `attested_at`, `reason`) recording that each row is a different subject or that row counting is acceptable. | Validation tests for both models. |
| AEG-POL-004 | P0 | `anchors` lists QIs that must be non-null. Rows with a null anchor are quarantined with `MISSING_ANCHOR`. | Gate test. |
| AEG-POL-005 | P0 | `transaction_mode`: `ROW_LEVEL_SPLIT` (default) or `ALL_OR_NOTHING`, with `all_or_nothing_action`: `QUARANTINE` (default) or `REJECT`. | Gate tests for each combination. |
| AEG-POL-006 | P0 | `quarantine`: `mode` (`AUGMENTED` default or `JSON_BLOB`), namespace or location, `retention_days`. | Adapter tests create both table layouts. |
| AEG-POL-007 | P0 | The policy hash (SHA-256 over canonical JSON) MUST be recorded in snapshots, commit metadata, quarantine rows and ledger entries. Aegis MUST refuse to use a snapshot whose class-key fingerprint (Section 6.13) differs from the active policy's. | Test: change a normalization rule; the snapshot is rejected and a rebuild starts. |
| AEG-POL-008 | P0 | Changing a policy field that affects class keys (QI set, normalization, generalization, subject model) MUST trigger a background trie build at a storage watermark, followed by an atomic cut-over. Batches are evaluated under the old policy until cut-over. Changes to `k` alone take effect immediately without a rebuild. The cut-over MUST be logged (and recorded in the ledger from P1). | Test: cut-over under concurrent load; no batch is evaluated against a half-built trie. |
| AEG-POL-009 | P0 | A batch containing a column not classified in the policy MUST be refused in `ENFORCE` (`UnclassifiedColumnError`) and reported in `SHADOW`. | Gate test. |
| AEG-POL-010 | P0 | `sensitive_columns` are passed through unchanged. Documentation MUST note that rare sensitive values (for example rare diagnosis codes) can themselves identify people, so stewards decide per column whether to treat them as QIs. | Docs review checklist. |

### 6.4 Direct Identifiers (AEG-PII)

Aegis focuses on quasi-identifiers. Direct identifiers are expected to be scrubbed upstream. Aegis records how each one is stored, checks that the declaration holds, and never transforms identifier values itself.

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-PII-001 | P0 | Every direct-identifier column MUST be declared under `identifiers` with `form`: `REMOVED` (column absent or all null), `KEYED_TOKEN` (pseudonym from a keyed process such as HMAC or a tokenization vault), `MASKED` (partially hidden, for example last four SSN digits), `UNKEYED_HASH` (plain hash of the raw value) or `RAW`. | Validation tests per form. |
| AEG-PII-002 | P0 | A `KEYED_TOKEN` declaration MUST include `format` (regular expression, or prefix plus length plus alphabet), `tokenizer` (producing system), `key_custodian`, `attested_by` and `attested_at`. | Validation test: missing attestation fields rejected. |
| AEG-PII-003 | P0 | In `ENFORCE` mode: `REMOVED` and `KEYED_TOKEN` pass through unchanged; `MASKED` requires `masked_handling`: `PASS` or `QUASI_IDENTIFIER` (then the column is also listed as a QI); `UNKEYED_HASH` and `RAW` MUST cause policy validation to fail (`PolicyValidationError`), because an unkeyed hash of an SSN or email can be reversed by dictionary attack. In `SHADOW` mode all forms are accepted and identifier columns are ignored. | Validation tests. |
| AEG-PII-004 | P0 | **Scrub verification** runs on every batch, on every row, for columns declared `KEYED_TOKEN` or `MASKED`: (a) values MUST match the declared format; (b) values MUST NOT match any raw-identifier pattern. The default pattern set covers US SSN, email address, phone number (E.164 and NANP) and payment card numbers (13-19 digits passing the Luhn check). Patterns are configurable per column. Disabling them requires a `justification`. For `REMOVED` columns, the column MUST be absent or entirely null. | Unit tests per pattern, including false-hit configuration (for example 9-digit order numbers). |
| AEG-PII-005 | P0 | If scrub verification fails, the whole batch MUST be refused with `ScrubVerificationError`. Nothing is written to the protected table, the quarantine store or the spool, because doing so would copy raw identifiers into another store. The error, log line and metric carry the column name, the failed check and the match count only, never values. | Test: one raw SSN in a token column refuses the batch; no store receives any row; logs contain no value. |
| AEG-PII-006 | P0 | Identifier columns MUST NOT be part of the class key, except `MASKED` columns declared as QIs. The `KEYED_TOKEN` column marked `subject: true` MAY be the `entity_key`. | Gate test. |
| AEG-PII-007 | P0 | Scrub verification MUST be vectorized over Arrow string arrays and included in benchmark reports. | Benchmark report shows its cost separately. |

### 6.5 Normalization, Generalization and Encoding (AEG-NRM)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-NRM-001 | P0 | Normalization and generalization MUST be implemented once in the Rust core and used for baseline load, change hydration, evaluation and release. The Python layer MUST NOT reimplement them. | Code review rule. Property test: the same values through each path give identical class keys. |
| AEG-NRM-002 | P0 | String rules per QI: trim; Unicode NFC (NFKC optional); `case: fold` (default for categorical QIs, Unicode default case folding) or `preserve` (default for code-like QIs); optional internal whitespace collapse. | Unit tests including Turkish dotted I and combining characters. |
| AEG-NRM-003 | P0 | Numeric-string rules: declared zero-padding width (for example ZIP width 5); unparsable values are quarantined with `INVALID_VALUE`. | Unit tests: `2138` becomes `02138`; `21a38` is quarantined. |
| AEG-NRM-004 | P0 | NULL, None, empty-after-trim and NaN map to a reserved null value that matches only itself. Signed float `-0.0` canonicalizes to `+0.0` so signed zeros do not split equivalence classes. Infinities are quarantined with `INVALID_VALUE`; they are not clamped. | Unit tests. |
| AEG-NRM-005 | P0 | Generalization is opt-in per QI (identity when absent). Functions: integer bins (width and origin, or explicit edges), float bins or rounding, date truncation (month, quarter, year), string prefix, top-coding and bottom-coding, explicit value maps. All parameters are static in the policy. Values outside a declared domain are top- or bottom-coded only if declared; otherwise they are quarantined with `OUT_OF_DOMAIN`. | Unit tests per function, including domain edges. |
| AEG-NRM-006 | P0 | **Write-through.** Admitted rows MUST be written with the evaluated (normalized and generalized) QI values. The stored representation keeps the column type: numeric bins are stored as the bin's lower edge, top-coded values as the top-coding threshold, truncated dates as the first day of the period, prefixes as the prefix string, mapped values as the mapped value. Raw QI values MUST NOT be written to the protected table. | Integration test: age 37 with 5-year bins is stored as 35; read back from each adapter. |
| AEG-NRM-007 | P0 | Categorical dictionaries are an internal encoding detail. They MUST be persisted in snapshots and stable across restarts. | Snapshot round-trip test. |
| AEG-NRM-008 | P0 | **Out-of-vocabulary values.** A categorical value not in the dictionary MUST be counted by its exact normalized value. Distinct novel values MUST NOT share a counter or placeholder token. A class with a novel value has `c_hist = 0` and is admitted only if its candidate count reaches k. Admitted novel values are added to the dictionary and trie in Step I. | Test: `occupation = falconer` x2 and `astronaut` x3 in one batch, other QIs equal, k = 5: all five rows quarantined. |
| AEG-NRM-009 | P0 | Reserved values (null and any internal sentinel) MUST be encoded out of band so they can never equal a real value such as the string `"<NULL>"`. | Unit test with literal `"<NULL>"` input. |

### 6.6 Profiling and Column Classification (AEG-PRO)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-PRO-001 | P0 | `aegis profile` MUST combine catalog metadata (types, nullability, column comments such as `aegis:qi`, `aegis:id`, `aegis:op`, `aegis:sensitive`) with a data sample (default 10,000 rows, engine-native sampling where available). | Runs against DuckDB fixtures (Oracle in P1). |
| AEG-PRO-002 | P0 | Output MUST be a policy with `status: draft`. `ENFORCE` MUST refuse draft policies. | Validation test. |
| AEG-PRO-003 | P0 | Classification signals and default outcomes, each with a reason string: **Direct identifier** if a PII pattern matches (SSN, email, phone, MRN-like, name-like columns) OR sample uniqueness >= 0.95 on a non-date, non-measure column. The proposed form is `KEYED_TOKEN` if values match a consistent token shape, `UNKEYED_HASH` if they are fixed-length hex of 32, 40 or 64 characters, `RAW` if raw patterns match, and otherwise left for the steward. **QI** if a demographic or geographic name pattern matches (age, birth, sex, gender, race, ethnicity, ZIP, postal, marital, occupation, education) OR a catalog comment says so. **Operational** if an operational pattern matches (`*_at`, `ingested_*`, `etl_*`, `*_batch_id`, `row_version`). Timestamps default to operational. Demographic dates (birth, admission, discharge, death, service) default to QI. **Unclassified** otherwise. | Classification fixture suite with expected outcomes, including a 100%-unique `admission_date` that MUST be proposed as QI, not direct identifier. |
| AEG-PRO-004 | P0 | The profiler MUST NOT propose generalization rules in the policy (identity by default). It MUST report projected quarantine rates and coarsening suggestions (AEG-MODE-003). | Draft policy has no generalization blocks; report has suggestions. |
| AEG-PRO-005 | P0 | The profiler MUST report the projected quarantine rate of the draft policy, using a full `GROUP BY` over the table (`--estimate full`, default when the table is under a configurable size) or a sample estimate labelled as such. | Report contains rate and method. |
| AEG-PRO-006 | P0 | If a column is proposed as `KEYED_TOKEN` and is repeated across rows in the sample (several rows per value), the profiler MUST propose it as `entity_key` with `subject: true` and `subject_model: ENTITY`. Otherwise it proposes `EVENT` and leaves `event_attestation` empty for the steward. | Fixture tests. |
| AEG-PRO-007 | P0 | The profiler MUST propose Stage 1 cliques (AEG-SPA-003) over Stage-1-eligible QIs. | Fixture test. |
| AEG-PRO-008 | P0 | Documentation and output MUST NOT claim that Aegis achieves HIPAA Safe Harbor or Expert Determination. Safe Harbor identifier categories MAY be used as classification signals. | Docs review checklist. |

### 6.7 Stage 2: Prefix Trie (AEG-IDX)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-IDX-001 | P0 | Stage 2 MUST be a prefix trie with one level per QI, mapping each full path (class key) to an exact count: distinct entities for `ENTITY`, rows for `EVENT`. Operations: `lookup`, `apply_increments(deltas, watermark)`, `apply_decrements(deltas)`, `watermark()`, `memory_bytes()`, `prefix_count(prefix)`. | Unit tests. |
| AEG-IDX-002 | P0 | Edge keys MUST be exact dictionary codes. Hashing MAY be used to locate children but MUST be followed by exact code comparison. | Test with forced hash collisions shows no merged counts. |
| AEG-IDX-003 | P0 | Levels are ordered by ascending distinct-value count, measured at build time (Milestone 3 found this cuts nodes by 40-55%). The order is stored in the snapshot and changes only on rebuild. Inner nodes MUST adapt their representation to fanout (small sorted arrays for small fanout, larger structures for large fanout). | Unit tests; node-count comparison against a fixed order on the NYC TLC dataset. |
| AEG-IDX-004 | P0 | For `ENTITY`, the trie MUST maintain per-(entity, class) row counts and per-class distinct-entity counts. An entity counts toward a class while it has at least one row in that class. Multi-row encounters by the same entity within a batch are recorded with their exact row count in class deltas so increments and decrements reflect actual row multiplicity. Entity identifiers MAY be stored as 128-bit hashes of the token (collisions merge entities and can only lower counts). | Tests: one entity with 5 rows in a class counts as 1; moving an entity between classes updates both. |
| AEG-IDX-005 | P0 | A packed-key hash map MUST be built as a benchmark baseline (not used in production paths). The trie is replaced only if the benchmark shows the hash map at least 2x better on both memory and latency on the reference datasets, and only by an owner-approved ADR. | `benches/` includes both; ADR `docs/adr/0001-stage2-structure.md` records results. |
| AEG-IDX-006 | P0 | `memory_bytes()` MUST be within 10% of allocator-measured usage. | Test with a counting global allocator. |
| AEG-IDX-007 | P0 | Memory ceiling `max_memory_mb` (default 512). If inserting new paths would exceed it, the trie becomes `SATURATED`. No new paths are inserted, and batches whose admission needs new paths go to the emergency spool with `MEMORY_PRESSURE`. Existing paths keep updating. A `MemoryPressureAlert` is raised. | Test with a small ceiling. |
| AEG-IDX-008 | P0 | Building from storage MUST stream record batches and use bounded memory beyond the trie itself. | Test: build from 10M synthetic rows with a capped reader buffer. |

### 6.8 Stage 1: Spatial Void Gate (AEG-SPA)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-SPA-001 | P0 | Stage 1 is enabled when the adapter reports bounds capability and the policy has `stage1.enabled: true` (default). Adapters without bounds (Oracle) MUST report Stage 1 as unavailable; the gate then runs Stage 2 only and degraded mode spools. | Capability test per adapter. |
| AEG-SPA-002 | P0 | Stage-1-eligible QIs are those with an order-preserving representation in storage statistics: integer, float, decimal, date, timestamp (when declared a QI) and boolean. String QIs are not eligible in v3 (engine statistics truncate or compare them lexicographically). | Unit test of eligibility rules. |
| AEG-SPA-003 | P0 | Cliques of at most 3 eligible QIs are declared in the policy (`stage1.cliques`), proposed by the profiler with the Milestone 3 greedy normalized-mutual-information cover. Every eligible QI MUST belong to at least one clique. | Validation and cover-algorithm tests. |
| AEG-SPA-004 | P0 | Bounds come only from statistics the storage engine records: DuckDB row-group statistics (P0), Delta `add.stats` (P1), Iceberg manifest `lower_bounds`/`upper_bounds` (P1). A file missing statistics for a column is unbounded in that dimension. Where the engine reports row counts, the adapter MUST check that the bounds entries cover all rows of the version. If they do not, Stage 1 is unavailable for that version. | Tests: missing stats treated as unbounded; coverage mismatch disables Stage 1. |
| AEG-SPA-005 | P0 | Bounds MUST over-cover (PC-7). Bounds that include deleted, superseded or not-yet-visible rows are acceptable. Bounds MUST be refreshed for each new storage version (Step I and change hydration). | Property test: every stored row lies inside the bounds used for its version. |
| AEG-SPA-006 | P0 | Bounds ingestion maps per-column bounds through normalization and generalization (`min' = g(min)`, `max' = g(max)`). Per clique, each dimension is quantized to an order-preserving 16-bit code over the domain spanned by all file boxes of the version (monotone, clamped). Each file box maps to a Morton interval `[z(min corner), z(max corner)]` (at most 48 bits, stored as `u64`). Lookup finds all intervals containing the point's Morton code in `O(log M + m)` (filter; if point code precedes all intervals, return void immediately), then tests exact per-column containment against the raw bounds of those files (refine). A clique proves `c_hist = 0` when no file box contains the point. | Property tests: no false voids against brute-force box checks; Morton monotonicity test; baseline raw-bounds test. |
| AEG-SPA-007 | P0 | Stage 1 roles: (a) **fast path**: for classes below k in the batch, a proven zero skips the Stage 2 lookup; (b) **degraded mode**: while Stage 2 is unavailable (cold start, rebuild, corruption, policy cut-over), classes resolved by the short-circuit or a proven zero are decided, all others are spooled; (c) **consistency cross-check**: per `stage1.cross_check` (`sampled` with rate, default 0.01, `always`, or `off`), when a proven zero meets a non-zero Stage 2 count, raise `IndexInconsistencyError`, spool the batch, enter degraded mode and rebuild. | Tests for each role, including a deliberately corrupted trie detected by cross-check. |
| AEG-SPA-008 | P0 | Stage 1 MUST NOT admit any row. A proven zero only feeds Step F. | Test: a class with candidate count >= k in a void is admitted by the short-circuit, not by Stage 1. |
| AEG-SPA-009 | P0 | DuckDB clustered writes (`stage1.cluster_writes`, default false): admitted rows are sorted by the Morton code over all eligible QIs before insert, so row-group bounds stay tight. | Test: knockout ratio with clustering is higher than without on the reference dataset. |
| AEG-SPA-010 | P0 | Metrics: Stage 1 knockout ratio per clique, time in degraded mode, cross-check failures. | Metrics test. |

### 6.9 Gate (AEG-GATE)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-GATE-001 | P0 | The gate MUST implement the decision procedure of Section 4.5 exactly, including the fixpoint step. | Differential test suite (Section 10.2) passes with zero mismatches. |
| AEG-GATE-002 | P0 | Batch input MUST be accepted as Arrow data through the Arrow C Data Interface (PyCapsule protocol), without copying column buffers. A list-of-dicts input MAY be offered for convenience and is converted to Arrow first. | Test with PyArrow, Polars and DuckDB results; allocation counter shows no buffer copies. |
| AEG-GATE-003 | P0 | Separate execution paths for small and large batches (direct lookups vs hash aggregation) are allowed as optimizations. They MUST produce identical verdicts. The crossover size is configurable and set from benchmark data. | Differential test runs both paths. |
| AEG-GATE-004 | P0 | Each row MUST receive one verdict: `ADMITTED`, `QUARANTINED` or `SPOOLED`, with a reason code from: `BELOW_K`, `MISSING_ANCHOR`, `INVALID_VALUE`, `OUT_OF_DOMAIN`, `PROVENANCE`, `BURST`, `ALL_OR_NOTHING`, `MEMORY_PRESSURE`, `DEGRADED_MODE`, `INDEX_INCONSISTENCY`, `ENGINE_FAULT`. Batch-level refusals (`SchemaMismatchError`, `UnclassifiedColumnError`, `ScrubVerificationError`) raise exceptions and write nothing. | Unit tests per reason code. |

### 6.10 Commit Coordination and Concurrency (AEG-CON)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-CON-001 | P0 | Each evaluation MUST capture the trie watermark `W` and pass it as `expected_watermark` to the adapter commit. On `CommitConflictError`, changes are hydrated; if re-evaluation is required, the re-evaluated plan carries the hydrated watermark. | Unit test. |
| AEG-CON-002 | P0 | Trie increments MUST be applied only after the adapter reports a durable commit, and the trie MUST then be stamped with the new watermark. | Fault-injection test: crash between commit and increment; after restart and replay, counts are exact. |
| AEG-CON-003 | P0 | Multiple threads MAY evaluate concurrently. Readers MUST never observe part of one batch's increments. Python bindings MUST release the GIL during evaluation. | Stress test with 16 threads and the differential oracle; GIL release verified by parallel speed-up. |
| AEG-CON-004 | P0 | If the storage version advanced past `W` before commit: when every intervening commit was append-only, the commit MAY proceed after hydration, because counts only grew. When any intervening commit deleted or overwrote rows, the affected classes MUST be re-evaluated (Step G) against the hydrated trie before committing. | Tests for both cases with a concurrent foreign writer. |
| AEG-CON-005 | P0 | `batch_id` MUST be unique. Re-submitting a `batch_id` whose outcome is unknown MUST NOT commit it twice. | Test: retry after a simulated timeout. |
| AEG-CON-006 | P0 | Sibling fragments of a new class arriving in concurrent batches (for example 3 and 2 rows with k = 5) are quarantined and then released by the reconciler (AEG-QUA-006). This replaces the 2.3.0 staging buffer. Provisional target: release within 1 s of the completing commit in topology T1. | Test: two threads, 3 + 2 rows; after reconciliation all 5 rows are in the protected table and none remain quarantined. |
| AEG-CON-007 | P2 | An in-memory coalescing window MAY be added only if measured reconciliation latency is unacceptable, and only if held rows are durably spooled. | Decision recorded in an ADR. |

### 6.11 Quarantine and Reconciliation (AEG-QUA)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-QUA-001 | P0 | The quarantine store MUST be separate from the protected table: a separate schema, database or storage location, with its own access grants. The default name is `<table>_quarantine` in the policy's quarantine namespace. | Adapter tests verify location (and, for Oracle, that readers of the protected table cannot read it). |
| AEG-QUA-002 | P0 | `AUGMENTED` layout: protected-table columns holding the evaluated QI values, plus `_aegis_row_id`, `_aegis_batch_id`, `_aegis_policy_hash`, `_aegis_reason`, `_aegis_quarantined_at`, `_aegis_class_id` (keyed HMAC), `_aegis_state`, `_aegis_released_at`, `_aegis_release_batch_id`. `JSON_BLOB` layout: the same audit fields plus `payload_json`. | Adapter tests for both layouts. |
| AEG-QUA-003 | P0 | Identifier columns are written to quarantine only in their declared, verified form (`REMOVED` columns are omitted). | Test. |
| AEG-QUA-004 | P1 | In `ENFORCE` mode the quarantine store MUST be encrypted at rest using the engine's mechanism (Oracle TDE, S3 SSE-KMS). Startup MUST warn if this cannot be verified. | Adapter check test. |
| AEG-QUA-005 | P0 | `ALL_OR_NOTHING`: if any row of a batch is not admitted, no row is written to the protected table. With `QUARANTINE`, all rows go to quarantine (rows otherwise admissible get reason `ALL_OR_NOTHING`). With `REJECT`, nothing is written and `BatchRejectedError` is raised. | Gate tests. |
| AEG-QUA-006 | P0 | **Reconciler.** After every commit, and periodically, for each class with rows in state `QUARANTINED / BELOW_K` under the active policy hash: if `c_hist + c_quarantined >= k` (subject-model counts), release all of the class's quarantined rows through the normal decision and commit path (including provenance checks when enabled). Released rows get state `RELEASED`, `_aegis_released_at` and `_aegis_release_batch_id`. The quarantined-count map is held in memory and counted in memory accounting. | Tests: single-thread and concurrent release; release is idempotent under retry. |
| AEG-QUA-007 | P0 | Rows quarantined under a different policy hash are never released automatically. `aegis quarantine reevaluate` re-runs them under the active policy. | Test. |
| AEG-QUA-008 | P1 | Retention: rows older than `retention_days` are purged. Erasure: `aegis quarantine erase` removes rows by entity or batch. Both write ledger erasure entries. | Tests with ledger verification after erasure. |

### 6.12 Deletions and Erosion (AEG-DEL)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-DEL-001 | P1 | `retract()` MUST follow decrement-first: decrement the trie, then delete in storage. If the delete fails, the trie MAY be re-incremented only once it is certain the delete did not commit. Otherwise it stays decremented, which is safe. | Fault-injection tests at each step. |
| AEG-DEL-002 | P1 | `deletion_consistency`: `STRICT` (all deletions go through `retract()` of a single gate authority, so the trie never overestimates) or `EVENTUAL` (deletions observed through the change feed with configured maximum lag L; I1 may be violated for classes with concurrent deletions within L, and such cases are reported). `STRICT` is the default in T1. `EVENTUAL` is required in T2 unless one deletion authority is designated. The active level MUST appear in reports and the ledger. | Configuration validation tests; lag metric exported. |
| AEG-DEL-003 | P1 | After any decrement that takes a class from >= k to between 1 and k-1, Aegis MUST emit an `ErosionEvent` (class id as keyed HMAC, counts, watermark) to metrics and the ledger, within the hydration lag plus 1 second. | Test: delete one of five rows; event emitted. |
| AEG-DEL-004 | P1 | Aegis MUST NOT modify protected-table rows automatically to remediate erosion. `aegis erosion list` shows open events for stewards. | Code review rule; CLI test. |
| AEG-DEL-005 | P1 | An UPDATE that changes QI values is a delete followed by an insert. The insert goes through the gate. | Test. |

### 6.13 Schema Evolution (AEG-SCH)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-SCH-001 | P0 | A batch missing any QI column MUST be refused with `SchemaMismatchError`. Nothing is written. | Test. |
| AEG-SCH-002 | P0 | Columns not in the policy are handled by AEG-POL-009. When the name matches a demographic pattern, the error MUST include `UnregisteredQuasiIdentifierAlert` as its cause. | Test with a new `ethnicity` column. |
| AEG-SCH-003 | P0 | The schema signature (class-key fingerprint) is SHA-256 over QI names, order, declared types, normalization and generalization specs, and subject model. It binds snapshots and policies; a mismatch forces a rebuild. | Test. |
| AEG-SCH-004 | P1 | Adding a QI is a policy change handled by AEG-POL-008. | Test. |

### 6.14 Persistence and Recovery (AEG-PER)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-PER-001 | P0 | Snapshot format: fixed preamble (magic bytes, format version), a header (policy hash, schema signature, watermark, creation time, level order, SHA-256 of body), then the body (dictionaries, trie, entity map, quarantined-count map). Readers MUST reject unknown format versions and checksum mismatches. | Round-trip and corruption tests (flipped byte detected). |
| AEG-PER-002 | P0 | A background thread writes snapshots every T seconds (default 60), after N admitted records (default 100,000), and on graceful shutdown. Graceful shutdown requires an explicit `close()` or context-manager exit, with the host installing signal handlers. Rust `Drop` MUST NOT be relied on for shutdown persistence. | Test: SIGTERM handled by the CLI host writes a final snapshot. |
| AEG-PER-003 | P0 | Durability protocol: write a temporary file, `fsync` it, `rename` it over the target, then `fsync` the directory. | Crash-simulation test: kill during write leaves the old snapshot intact. |
| AEG-PER-004 | P0 | Recovery: load the snapshot, verify the header against the active policy and schema signature, replay changes from the snapshot watermark through `stream_changes()`, then leave degraded mode. If the change feed is unavailable or the snapshot is invalid, rebuild from storage. Until caught up, the gate runs in degraded mode (Stage 1 plus short-circuit; everything else spooled). | Tests for each path. |
| AEG-PER-005 | P1 | Snapshots MUST be encrypted at rest (AES-256-GCM; key from KMS or environment) and written with file mode 0600. | Test. |
| AEG-PER-006 | P0 | The first build MUST produce a baseline report: number of classes below k and rows affected in existing data. The report is a file; it MUST NOT be written to logs. | Test on a fixture with known violations. |

### 6.15 Fault Handling and Emergency Spool (AEG-FLT)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-FLT-001 | P0 | Fail closed: no row reaches the protected table without a computed verdict. | Fault-injection suite. |
| AEG-FLT-002 | P0 | The emergency spool stores faulted batches as encrypted Arrow IPC files (AES-256-GCM; key from KMS or environment). The spool directory MUST be on durable storage; Aegis MUST warn when it detects tmpfs or a known ephemeral path. | Tests for encryption and warning. |
| AEG-FLT-003 | P0 | `aegis spool drain` re-evaluates spooled batches in arrival order through the normal path. It is idempotent by `batch_id`. | Test. |
| AEG-FLT-004 | P0 | Documented caller contract: an exception, timeout or process crash means "not admitted", and the caller MUST NOT write the batch by other means. Because an OOM kill cannot be handled in-process, this contract is part of I4. | Docs; example pipelines follow it. |
| AEG-FLT-005 | P0 | The spool has a capacity limit. When it is full, `admit()` raises `SpoolFullError` (back-pressure). Data is never dropped. | Test. |

### 6.16 Audit Ledger (AEG-AUD)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-AUD-001 | P1 | The ledger is append-only. It records every batch decision, release, erasure, erosion event, policy cut-over, mode change and scrub-verification refusal. | Tests per event type. |
| AEG-AUD-002 | P1 | Entry content: sequence number, timestamp, `batch_id`, policy hash, watermark before and after, counts by verdict and reason, Merkle root over `(row id, content hash)` of quarantined rows, previous entry hash. Raw QI values and identifier values MUST NOT appear. Class ids are HMAC-SHA256 with an audit key. | Test: grep ledger for fixture literals finds none. |
| AEG-AUD-003 | P1 | `H_i = SHA-256(H_{i-1} \|\| canonical(entry_i))`. Entries (or blocks of entries) are signed with Ed25519. The signing key is held outside the database (KMS, HSM or a file with restricted permissions). | Tampering tests: altered, deleted and inserted entries are detected. |
| AEG-AUD-004 | P1 | The chain head is anchored periodically (default hourly) to an external append-only location (S3 Object Lock or an RFC 3161 timestamp authority). Verification checks signatures, chain, anchors and the quarantine store against Merkle roots, accounting for erasure entries. | Test: an insider rewriting the whole chain is detected via anchors. |
| AEG-AUD-005 | P1 | `aegis ledger verify` performs the checks of AEG-AUD-004 and exits non-zero on any failure. | CLI test. |

Regulatory context: the ledger supports audit-control obligations such as the HIPAA Security Rule, 45 CFR 164.312(b). It does not by itself establish compliance with any regulation.

### 6.17 Adversarial Controls (AEG-ADV)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-ADV-001 | P0 | Per-row verdicts are returned only to the calling pipeline identity. Network-exposed interfaces MUST authenticate callers and MUST NOT return per-row verdicts to data providers by default; they acknowledge receipt and process asynchronously. Rationale: an observed verdict is a membership oracle (a single admitted row implies `c_hist >= k-1`). | API tests. |
| AEG-ADV-002 | P0 | Reading the quarantine store and running `aegis inspect` require authorization. | Tests. |
| AEG-ADV-003 | P2 | Provenance diversity (opt-in): `provenance.column` and `min_distinct_sources`. A class receiving new rows is admitted only if its subjects (history plus candidates) come from at least `min_distinct_sources` sources. Failing rows are quarantined with `PROVENANCE`. Per-class source counts are included in memory accounting. | Test: k-1 decoys from one source do not release a target row. |
| AEG-ADV-004 | P2 | Burst detection (opt-in): per-source arrival-rate baselines (per source, not per class, to bound memory). Rows from a source exceeding the configured z-score are quarantined with `BURST` pending review. | Test. |
| AEG-ADV-005 | P2 | The reconciler MUST apply the same provenance and burst checks before release. | Test. |
| AEG-ADV-006 | P2 | Network endpoints (for example the Iceberg proxy) SHOULD apply a configurable minimum response time per request. Random jitter alone MUST NOT be relied on. | Timing-distribution test. |

### 6.18 Storage Adapters (AEG-ADP)

#### 6.18.1 Contract (summary)
The full Python contract, with types, is specified in `IMPLEMENTATION_REQUIREMENTS.md`. Every adapter provides:

| Method | Purpose |
| :--- | :--- |
| `connect()`, `close()`, context manager | Lifecycle |
| `capabilities()` | Flags: `atomic_multi_table`, `change_feed`, `stage1_bounds`, `deletes`, `permission_check`, `row_counts` |
| `describe_schema()` | Arrow schema with catalog comments as field metadata |
| `sample(rows)` | Profiling sample |
| `open_snapshot(columns)` | Consistent read at one storage version; returns `(watermark, reader)` |
| `current_watermark()` | Latest storage version |
| `stream_changes(since, columns)` | Inserted and deleted rows since a watermark, with a foreign-write flag |
| `stage1_bounds(columns)` | `(watermark, bounds table)`: per file or row group, per column min and max, row count |
| `commit(admitted, quarantined, batch_id, expected_watermark, metadata)` | Durable, idempotent write of both sets; returns the new watermark or raises `CommitConflictError` |
| `read_quarantined(filter)`, `mark_released(row_ids, release_batch_id)` | Reconciler support |
| `delete(rows, batch_id)` | P1, used by `retract()` |
| `read_new_rows(since_value)` | P1, mode M5 monitoring |
| `check_enforcement()` | Permission report |

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-ADP-001 | P0 | All adapters implement the contract and pass the shared adapter conformance suite. | Conformance suite green per adapter. |
| AEG-ADP-002 | P0 | Atomicity: adapters with `atomic_multi_table` write both sets in one transaction. Others MUST write quarantine first (idempotent by `batch_id`), then the protected table with `batch_id` in commit metadata. On restart, partial outcomes are resolved by checking for the `batch_id`. | Fault-injection tests between the two writes. |
| AEG-ADP-010 | P0 | `MemoryAdapter`: pure Arrow, reference behaviour for tests, including synthetic per-chunk Stage 1 bounds. | Conformance suite. |
| AEG-ADP-011 | P0 | `DuckDBAdapter`: file or `:memory:` database; both writes in one transaction; watermark from an Aegis version table; change feed via `_aegis_batch_id` and the Aegis batch table; Stage 1 bounds from row-group statistics with the coverage check of AEG-SPA-004; optional clustered writes (AEG-SPA-009). Enforcement is documented as process-level (embedded engine). | Conformance suite plus the Margaret Holden end-to-end test (Section 10.3). |
| AEG-ADP-020 | P1 | `DeltaAdapter` (delta-rs `deltalake`): watermark is the table version; commit metadata carries Aegis fields; `stream_changes` replays add and remove actions, reading only QI columns of added files; Stage 1 bounds from `add.stats` (columns beyond the engine's indexed-column limit are unbounded); the quarantine table is a separate Delta table at a separate location. | Conformance suite against a local Delta table and MinIO. |
| AEG-ADP-021 | P1 | `IcebergCatalogProxy` (mode M2): forwards all REST calls except table commits; evaluates `CommitTableRequest` by reading QI columns of added data files; Stage 1 bounds from manifest column bounds; on rejection returns HTTP 400 with a structured error body (never 409). | Integration test with a REST catalog container and a Spark or PyIceberg writer. |
| AEG-ADP-022 | P1 | For rejected Iceberg commits, the proxy MUST delete the rejected data files when it has permission, or emit a cleanup task otherwise. Deployment docs MUST require the write-staging location to be access-restricted with a lifecycle expiry. | Test: rejected files removed. |
| AEG-ADP-030 | P1 | `OracleAdapter` (`python-oracledb`, thin mode by default): array-bound `executemany` inserts; both writes in one transaction; watermark is the SCN (`DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER`); consistent reads with `AS OF SCN`; `check_enforcement` uses `ALL_TAB_PRIVS`; Stage 1 unavailable; foreign-write detection uses Aegis audit columns; mode M5 support via `read_new_rows`. LogMiner or GoldenGate integration is out of scope for v3. | Conformance suite against Oracle Database Free in a container. |
| AEG-ADP-040 | P2 | C ABI for mode M4: open from snapshot, evaluate a batch, refresh, close. Read-only engine. Feasibility spike first. | Spike report; C test harness. |
| AEG-ADP-050 | - | PostgreSQL, Snowflake and Hudi adapters are out of scope for v3. The contract MUST NOT prevent them. | Design review. |

### 6.19 Python API (AEG-API)

```python
from aegis import AegisGate, Policy
from aegis.adapters.duckdb_adapter import DuckDBAdapter

policy = Policy.load("policies/clinical_encounters.json")
with DuckDBAdapter("warehouse.duckdb", table="clinical_encounters") as adapter:
    with AegisGate(policy, adapter, state_dir="state/") as gate:
        result = gate.admit(arrow_batch, batch_id="2026-10-15T10:00:00Z-000042")
        print(result.admitted_count, result.quarantined_count, result.verdict)
```

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-API-001 | P0 | Public Python API: `AegisGate`, `Policy`, `AdmissionResult` and enums (`BatchVerdict`, `RowVerdict`, `ReasonCode`), exceptions in `aegis.exceptions` (`SchemaMismatchError`, `UnclassifiedColumnError`, `ScrubVerificationError`, `BatchRejectedError`, `CommitConflictError`, `SpoolFullError`, `EnforcementPointError`, `PolicyValidationError`, `IndexInconsistencyError`). | API surface test (`__all__`). |
| AEG-API-002 | P0 | Type hints on all public functions; `py.typed` shipped; `mypy --strict` clean on the public package. | CI. |
| AEG-API-003 | P0 | No row content in exception messages. Exceptions carry counts, column names and reason codes only. | Test. |

### 6.20 Command-Line Interface (AEG-CLI)

| Command | Ph | Purpose |
| :--- | :--- | :--- |
| `aegis profile --source <uri> --table <t> --out policy.json` | P0 | Draft policy with classification reasons, proposed identifier forms, subject model, Stage 1 cliques, projected quarantine rate and coarsening suggestions |
| `aegis policy validate policy.json` | P0 | Schema and semantic validation |
| `aegis audit --baseline <path> --candidates <path> --policy <p>` | P0 | Offline audit of files; exit code 1 if any row would be quarantined |
| `aegis shadow-report --policy <p> --since <time>` | P0 | Shadow-mode report (AEG-MODE-002, -003) |
| `aegis benchmark --dataset <name\|path> --rows N --threads T` | P0 | Benchmark protocol runner (Section 10.4) |
| `aegis inspect --policy <p> --limit 20` | P0 | Authorized quarantine inspection |
| `aegis quarantine drain\|reevaluate\|erase` | P0/P1 | Reconciliation, re-evaluation under a new policy, erasure |
| `aegis spool drain` | P0 | Re-evaluate spooled batches |
| `aegis snapshot inspect <file>` | P0 | Print header fields and integrity status |
| `aegis stage1 inspect --policy <p>` | P0 | Show cliques, bounds coverage and knockout statistics |
| `aegis verify-index` | P1 | Compare Stage 2 with storage counts |
| `aegis ledger verify` | P1 | Verify chain, signatures, anchors |
| `aegis erosion list` | P1 | Open erosion events |
| `aegis monitor --policy <p>` | P1 | Run mode M5 against an operational table |
| `aegis proxy serve --config proxy.yaml` | P1 | Run the Iceberg catalog proxy |

Exit codes: 0 success, 1 violations found (audit) or verification failure, 2 usage error, 3 configuration error, 4 runtime failure.

### 6.21 Observability (AEG-OBS)

| ID | Ph | Requirement | Acceptance criterion |
| :--- | :--- | :--- | :--- |
| AEG-OBS-001 | P0 | Prometheus-compatible metrics (optional `/metrics` exporter) and `gate.get_metrics()`: `aegis_rows_evaluated_total`, `aegis_rows_admitted_total`, `aegis_rows_quarantined_total{reason}`, `aegis_rows_spooled_total{reason}`, `aegis_batches_refused_total{error}`, `aegis_batch_evaluation_seconds` (histogram, per batch), `aegis_trie_classes`, `aegis_trie_memory_bytes`, `aegis_trie_watermark_lag_seconds`, `aegis_snapshot_age_seconds`, `aegis_spool_batches`, `aegis_quarantine_open_rows`, `aegis_reconciler_released_total`, `aegis_stage1_knockout_ratio{clique}`, `aegis_degraded_mode` (gauge), `aegis_cross_check_failures_total`; from P1 `aegis_erosion_events_total`, `aegis_foreign_writes_total`. | Metric names and types test. |
| AEG-OBS-002 | P0 | Latency is observed per batch, not per row. | Code review. |
| AEG-OBS-003 | P0 | Metric labels MUST be limited to table, policy version, clique index, reason and error name. QI values, identifier values, class keys and row content MUST NOT appear in metrics or logs. | Test: fixture literals absent from captured logs and metrics. |
| AEG-OBS-004 | P0 | Logs follow Section 9.2 and use structured fields (`logging` in Python, `tracing` in Rust). | Format test. |

---

## 7. Non-Functional Requirements

### 7.1 Performance
The measured baseline is the Python prototype (Appendix A). Targets below are *provisional* (Section 0.1). P0 MUST publish a benchmark report following Section 10.4 and then confirm or revise every target in this table.

| ID | Ph | Requirement | Provisional target |
| :--- | :--- | :--- | :--- |
| AEG-PERF-001 | P0 | Evaluation throughput, Rust core, Arrow input in memory, warm trie, d <= 8, single core, NYC TLC replay | >= 1,000,000 rows/s (prototype: 247,094 rows/s) |
| AEG-PERF-002 | P0 | Micro-batch evaluation latency, 1,000 rows, p99, excluding the storage commit | <= 2 ms |
| AEG-PERF-003 | P0 | Trie build from the 2,371,699-row NYC TLC history | <= 3 s (prototype: 13.98 s) |
| AEG-PERF-004 | P0 | Snapshot load for 1,000,000 classes; change replay rate | <= 1 s; >= 1,000,000 changed rows/s |
| AEG-PERF-005 | P0 | Historical data files read during `admit()` | 0 bytes, measured by adapter I/O counters. Stage 1 reads only statistics. Commit-time hydration (AEG-CON-004) reads only files committed after `W`. |
| AEG-PERF-006 | P0 | Stage 1 bounds refresh after a commit (DuckDB, 1,000 row groups) | <= 20 ms |
| AEG-PERF-007 | P0 | Comparison baselines in every report | DuckDB full scan, an indexed or materialized count table (DuckDB; Oracle in P1), the packed-key hash map (AEG-IDX-005), the Python prototype, and Stage 2 with Stage 1 disabled |

Per-row Python calls are a convenience and have no performance target. Throughput claims apply to the Arrow batch API.

### 7.2 Memory Model
Memory is estimated and reported per component:

```
M_total = N_nodes * b_node + N_leaf * b_leaf   (Stage 2 trie)
        + P * b_pair                           (ENTITY only: P distinct (entity, class) pairs)
        + D                                    (dictionaries for categorical values)
        + Q * b_qclass                         (quarantined-count map: Q quarantined classes)
        + F * c * b_box                        (Stage 1: F files or row groups, c cliques)
        + S * b_source                         (P2 provenance: S (class, source) pairs)
```

| ID | Ph | Requirement | Provisional target |
| :--- | :--- | :--- | :--- |
| AEG-MEM-001 | P0 | Average bytes per stored class for the `EVENT` trie on NYC TLC (558,450 classes, 1,182,962 prototype nodes, d = 7) | <= 64 B/class, about 36 MB (prototype: 270.76 MB in CPython) |
| AEG-MEM-002 | P0 | The benchmark report MUST give each term of the model separately for each reference dataset. | Reported |

Note: the presentation's estimate of about 14 MB assumes a static double-array trie (about 12 bytes per node). A static structure cannot absorb incremental updates without rebuilds, so this specification does not adopt that figure.

### 7.3 Reliability
* No acknowledged batch is lost: every row ends in the protected table, the quarantine store or the spool, or the batch is explicitly refused to the caller (AEG-FLT, AEG-ADP-002, AEG-PII-005).
* Recovery after a crash MUST complete without manual steps when the snapshot and change feed are available (AEG-PER-004).
* Recovery time objective (provisional): under 60 s for 1,000,000 classes plus 10,000,000 changed rows to replay. During recovery the gate runs in degraded mode rather than stopping.

### 7.4 Security
* Secrets (encryption keys, HMAC keys, signing keys, database credentials) come from KMS or environment variables. They MUST NOT appear in policies, snapshots, logs or exception messages.
* `aegis-core` MUST declare `#![forbid(unsafe_code)]`. `unsafe` is confined to the Python binding crate (Arrow C Data Interface import) and the C ABI crate, and each `unsafe` block carries a safety comment.
* CI runs `cargo audit`, `cargo deny` and `pip-audit`. Releases ship an SBOM.

### 7.5 Privacy of Aegis's Own Artifacts

| Artifact | Sensitivity | Required controls |
| :--- | :--- | :--- |
| Trie snapshot | Full frequency table of QI combinations | Encrypted at rest (P1), mode 0600, same access level as the protected table |
| Quarantine store | Most re-identifiable rows | Separate store and grants, encryption at rest, retention, erasure support |
| Emergency spool | Unevaluated batches | Encrypted, durable location, capacity limit |
| Audit ledger | Decisions and counts | No raw QI or identifier values; class ids as keyed HMACs; signed and anchored |
| Logs and metrics | Operational | No row content, QI values, identifier values or class keys |
| Profiler, baseline and shadow reports | Aggregates; may list rare classes | Files with restricted permissions |

### 7.6 Portability
* Linux x86_64 and aarch64 (manylinux wheels built with maturin). macOS supported for development on a best-effort basis.
* Python 3.10 or newer. Rust stable, with the minimum version pinned in `rust-toolchain.toml`.
* DuckDB 1.x, `deltalake` (delta-rs) current major, Oracle Database 19c or newer, Apache Iceberg REST catalog specification 1.x.

### 7.7 Maintainability
* Architecture decisions recorded as ADRs in `docs/adr/`.
* Line coverage of at least 90% for `aegis-core` and 85% for the Python package.
* `rustfmt`, `clippy -D warnings`, `ruff`, `mypy --strict` enforced in CI.

---

## 8. Repository Layout and Build

The authoritative layout, module responsibilities and build commands are in `IMPLEMENTATION_REQUIREMENTS.md` Section 3. Top level:

```
aegis/
├── Cargo.toml, pyproject.toml, rust-toolchain.toml
├── README.md, LICENSE (MIT), CHANGELOG.md, CONTRIBUTING.md
├── schemas/aegis-policy.schema.json
├── crates/
│   ├── aegis-core/      # forbid(unsafe_code): policy, normalization, Stage 1, Stage 2, gate,
│   │                    # reconciliation logic, snapshots, spool encryption, metrics
│   ├── aegis-py/        # PyO3 bindings, Arrow PyCapsule import
│   └── aegis-ffi-c/     # P2: extern "C" API for Oracle callouts
├── python/aegis/        # orchestration, adapters, profiler, CLI
├── docs/                # architecture, threat model, operations, ADRs
├── examples/
├── benchmarks/
└── tests/
```

---

## 9. Engineering Conventions

### 9.1 Style
1. No emojis, icons or decorative symbols in code, comments, docstrings, logs, CLI output or documentation.
2. User-facing text is plain, professional English. Avoid filler and marketing words such as "holistic", "seamless", "seamlessly", "delve", "revolutionary", "supercharge", "cutting-edge".
3. Identifiers use standard database and statistics terms: `quasi_identifiers`, `class_key`, `admitted_rows`, `quarantined_rows`, `watermark`, `batch_id`, `leaf_count`, `morton_code`, `clique`.
4. Comments explain why, not what.

### 9.2 Logging
```
[INFO] 2026-10-15 10:30:00 table=clinical_encounters batch_id=000042 rows=1000 admitted=998 quarantined=2 seconds=0.0013
[WARN] 2026-10-15 10:30:01 table=clinical_encounters batch_id=000043 quarantined=1 reason=BELOW_K
[ERROR] 2026-10-15 10:30:02 table=clinical_encounters batch_id=000044 refused=ScrubVerificationError column=patient_token check=raw_pattern:ssn matches=1
```
Logs carry counts, identifiers of batches and columns, and reason codes only (AEG-OBS-003).

### 9.3 Errors
* Python: domain exceptions in `aegis.exceptions` (AEG-API-001).
* Rust: `thiserror` error enums; no panics across the FFI boundary (PyO3 and C ABI convert errors).

### 9.4 Repository and CI
* Repository `aegis` under the owner's GitHub account, created at the start of P0, MIT License.
* GitHub Actions: lint, Rust tests, Python tests (Linux x86_64 and aarch64), wheel builds, nightly differential run (1,000,000 cases), weekly benchmark run with stored reports.
* Commit messages in the imperative mood, one logical change per commit.

---

## 10. Verification Strategy

### 10.1 Reference Model
`tests/reference_model.py` is a deliberately simple Python implementation of Section 4: dictionaries of counts (or entity sets) keyed by class-key tuples, brute-force box checks for Stage 1, the decision procedure, reconciliation and deletions. It has no performance goals and should stay under about 400 lines so it can be checked by reading. It is the oracle for all differential tests.

### 10.2 Differential and Property Testing
* Generators (Hypothesis in Python, proptest in Rust) produce operation sequences: batches with duplicates, NULLs, novel values, missing anchors, invalid values and identifier columns (including raw values in token columns); deletions; changes to `k`; restarts (snapshot plus replay); degraded-mode windows; concurrent workers with random interleavings; injected faults (crash between commit and increment, adapter failure, failure between the two writes of a non-atomic adapter, corrupted trie).
* Assertions after every step:
  1. Row verdicts equal the reference model's verdicts. In degraded mode, spooled rows count as a match only if the reference model could not decide them from the short-circuit or Stage 1.
  2. I1: a `GROUP BY` over the protected table finds every class containing rows admitted by Aegis at size >= k, excluding classes with recorded erosion events.
  3. I2: trie count <= storage count for every class.
  4. Stage 1 never reports a void for a class present in storage (PC-7).
  5. Every input row is in exactly one of: protected table, quarantine store, spool, or an explicitly refused batch.
* CI runs at least 10,000 generated cases per commit. The nightly job runs 1,000,000.

### 10.3 Named Scenario Tests

| ID | Ph | Scenario | Expected result |
| :--- | :--- | :--- | :--- |
| S1 | P0 | Margaret Holden end-to-end (DuckDB). Baseline: 55 rows in 11 classes of 5. Stream: 20 rows matching existing classes plus Margaret `(age 88, hours_per_week 99, zip 02138)`. Run for both quarantine layouts. | 20 admitted; Margaret quarantined with `BELOW_K` |
| S2 | P0 | Novel values: `falconer` x2, `astronaut` x3, k = 5 | All 5 quarantined |
| S3 | P0 | `ENTITY` model: one patient token with 5 encounters in a new class | Quarantined; the class counts 1 entity |
| S4 | P0 | Concurrent siblings: 3 + 2 rows of a new class from two threads | Both quarantined, then released by the reconciler |
| S5 | P0 | Opt-in write-through: age 37 with 5-year bins | Stored as 35 |
| S6 | P0 | Crash after storage commit, before increment | After recovery, counts exact; no double count |
| S7 | P0 | Corrupted snapshot | Detected; degraded mode; full rebuild |
| S8 | P0 | `ALL_OR_NOTHING` with one failing row, both actions | No rows in protected table; quarantine or `BatchRejectedError` |
| S9 | P0 | Raw SSN in a column declared `KEYED_TOKEN` | `ScrubVerificationError`; nothing written to any store; log has column and count only |
| S10 | P0 | Policy declares an identifier as `RAW` with `ENFORCE` | `PolicyValidationError` |
| S11 | P0 | Memory ceiling reached | New-class batches spooled with `MEMORY_PRESSURE` |
| S12 | P0 | Short-circuit with fixpoint: class of 5 candidates, 1 removed by an anchor rule | Remaining 4 evaluated against history, not admitted by short-circuit |
| S13 | P0 | Stage 1 void on DuckDB: candidate outside all row-group boxes of a clique | Quarantined without a Stage 2 lookup (verified by counter) |
| S14 | P0 | Stage 1 void with candidate count >= k | Admitted by short-circuit |
| S15 | P0 | Cartesian spoof: point inside a row group's Morton interval but outside its box | Refine step proves void |
| S16 | P0 | Degraded mode at cold start (no snapshot) | Short-circuit and proven-void classes decided; others spooled; spool drained after rebuild |
| S17 | P0 | Cross-check: trie corrupted to report a count where Stage 1 proves zero | `IndexInconsistencyError`; batch spooled; rebuild |
| S18 | P1 | Deletion drops a class from 5 to 4 | `ErosionEvent` emitted; no automatic change to rows |
| S19 | P1 | Foreign append to a Delta table | `ForeignWriteDetected`; counts updated |
| S20 | P1 | Iceberg proxy rejects a commit with a singleton | HTTP 400; commit not visible; files removed |
| S21 | P1 | Ledger tampering: modify, delete, insert, rewrite whole chain | Each detected by `aegis ledger verify` |
| S22 | P1 | Operational monitoring (M5) on Oracle with raw identifiers present | Report produced; no writes; identifier columns ignored |

### 10.4 Benchmark Protocol
* **Datasets:** NYC TLC Yellow Taxi (2,964,624 rows split 2,371,699 history and 592,925 stream, 7 QIs as in Milestone 3); UCI Diabetes 130-US Hospitals (101,766 encounters); UCI Adult; synthetic generators (uniform and Zipf, d from 2 to 12, up to 10,000,000 classes, clustered and unclustered storage order).
* **Report:** CPU model, cores, RAM, storage type, OS, library versions; cold and warm runs; batch-size sweep (1, 10, 100, 1k, 10k, 100k, 1M); thread sweep; memory by model term; build time; snapshot size and load time; Stage 1 knockout ratio per clique (clustered and unclustered); FN and FP against the reference model.
* **Baselines:** AEG-PERF-007.
* Timing assertions belong only in benchmarks (criterion for Rust, `aegis benchmark` for end-to-end). Unit tests MUST NOT assert wall-clock times.

### 10.5 Soak and Fault Injection
P1 exit requires a 24-hour soak at a sustained rate, with random process kills every 5 to 30 minutes and adapter faults injected, followed by the differential assertions of 10.2 on the final state.

---

## 11. Delivery Phases

| Phase | Scope | Exit criteria |
| :--- | :--- | :--- |
| **P0: Dual-phase core and DuckDB** | Rust core (policy, identifier checks, normalization, opt-in generalization, Stage 2 prefix trie with entity model, Stage 1 per-clique gate with filter and refine, gate with degraded mode and cross-check, reconciler, snapshot, spool, metrics), Python bindings, Memory and DuckDB adapters (row-group bounds, optional clustered writes), profiler (DuckDB), P0 CLI commands, `SHADOW` and `ENFORCE`, reference model and differential suite, benchmark protocol, Stage 2 structure ADR | All P0 acceptance criteria pass; nightly differential run with 1,000,000 cases and zero mismatches; benchmark report published; provisional targets confirmed or revised in specification 3.1 |
| **P1: Lakehouse, Oracle and lifecycle** | Delta adapter, Iceberg catalog proxy, Oracle adapter (enforcement on research schemas and M5 monitoring), deletions and erosion, change hydration and foreign-write detection, `verify-index`, audit ledger, encryption at rest for snapshots and quarantine | All P1 acceptance criteria pass; 24-hour soak passes; ledger tampering tests pass |
| **P2: Extensions** | C ABI and Oracle in-database callout (after a feasibility spike), distributed-engine helpers (Spark broadcast with driver-side merge), provenance and burst controls, network response-time floor, coalescing window only if justified | Per-feature acceptance criteria pass; each optional feature justified by benchmark or steward requirement |

---

## 12. Decision Log

### 12.1 Decisions Made for 2.3.0 (2026-10-13 and 2026-10-14)

| # | 2.3.0 decision | 3.0.0 status | Notes |
| :--- | :--- | :--- | :--- |
| 1 | Rust core with PyO3 bindings and a C ABI shared library | Kept | C ABI moved to its own crate and to P2 |
| 2 | Row-level partitioning of mixed batches | Kept | `ROW_LEVEL_SPLIT` default |
| 3 | Binary snapshot sidecar, database bulk load as fallback | Kept, extended | Header, checksum, watermark replay, fsync protocol, degraded mode during recovery |
| 4 | Snapshot isolation with a 50 ms staging buffer | Replaced (confirmed 2026-10-15) | Watermark evaluation plus continuous durable reconciliation |
| 5 | Dual-crate Cargo workspace with maturin | Kept | Third crate for C ABI |
| 6 | Quarantine layout selectable: augmented (default) or JSON blob | Kept | Separate store |
| 7 | Automatic subspace clique decomposition above d = 6 with separate sub-tries | Modified | Cliques serve Stage 1 (proving zeros). The full-dimensional trie is always required to admit. |
| 8 | Full operational CLI (audit, benchmark, inspect) | Kept, extended | Section 6.20 |
| 9 | Explicit QI configuration first, automated profiler as fallback | Kept | Profiler output is a draft requiring approval |
| 10 | Direct identifiers excluded with an audit warning | Replaced (2026-10-15) | Declared identifier forms with scrub verification (Section 6.4) |
| 11 | Continuous attributes: smarter defaults, machine-configurable, timestamps not QIs | Kept, refined (2026-10-15) | Timestamps default to operational; generalization opt-in; suggestions in reports |
| 12 | Two-tier catalog and sample discovery with policy export | Kept | |
| 13 | Schema signature validation; halt on new demographic columns | Kept, extended | Applies to every unclassified column |
| 14 | Fail closed with encrypted emergency spool | Kept, extended | Durable location, back-pressure |
| 15 | Automated cohort re-evaluation and release | Kept | Reconciler in P0 |
| 16 | SHA-256 hash-chained audit ledger | Kept, extended | Signatures, external anchoring, no raw values |
| 17 | Provenance and source-diversity checks | Kept | Opt-in, P2 |
| 18 | Context-aware timing defense | Modified | Verdict access control primary (P0); response-time floor (P2) |
| 19 | NULL as a distinct token; mandatory anchor QIs | Kept | Reserved values out of band |
| 20 | Trie decrement on deletes with erosion warnings | Kept, extended (confirmed 2026-10-15) | Decrement-first; `STRICT` and `EVENTUAL` |
| 21 | Shared `<OOV>` token with zero historical count | Modified | Novel values counted by exact value |
| 22 | `ROW_LEVEL_SPLIT` and `ALL_OR_NOTHING` strategies | Kept | `ALL_OR_NOTHING` action defined |
| 23 | Ingestion normalization | Kept, extended | Unicode and per-column case rules |
| 24 | Embedded decentralized engines with change-feed refresh | Kept | Topology T2 |
| 25 | Asynchronous snapshots on interval, record delta and shutdown | Kept | Signal handling explicit |
| 26 | Memory ceiling with fail-closed spooling | Kept | |
| 27 | Arrow C Data Interface across the Python and Rust boundary | Kept | |
| 28 | Prometheus or OpenTelemetry metrics plus in-process stats API | Kept | Per-batch histograms; no value labels |
| 29 | Human-written code style rules | Kept | Section 9 |
| 30 | Product name Aegis; new repository in `/home/pavan/aegis` and on GitHub | Kept | |

### 12.2 Decisions Made on 2026-10-15

| # | Question | Decision |
| :--- | :--- | :--- |
| Q1 | Role of the dual-phase architecture | Named core architecture. Stage 2 trie mandatory from P0. Stage 1 wherever storage exposes bounds, with roles: fast-path skip, degraded mode, consistency cross-check. |
| Q2 | Stage 2 data structure | Prefix trie, ascending-cardinality order. Hash map only as a benchmark baseline; replacement requires at least 2x on memory and latency plus owner approval. |
| Q3 | Stage 1 bounds source | Storage-native only: DuckDB row-group statistics (P0), Delta and Iceberg file statistics (P1); Oracle unavailable. Optional Morton-ordered writes for DuckDB. |
| Q4 | Stage 1 geometry | Per-clique (at most 3 QIs), Morton interval filter, exact box refinement. |
| Q5 | Direct identifiers | QI-focused. Identifier forms declared; Aegis never scrubs; raw and unkeyed-hash refused in `ENFORCE`; per-batch scrub verification. |
| Q6 | Scrub verification failure | Refuse the whole batch; write nothing anywhere; alert with column and count only. |
| Q7 | Subject model | Keyed subject token proposed as `entity_key` with `ENTITY`; `EVENT` requires steward attestation. |
| Q8 | Scope | Enforce on publication-boundary tables; `SHADOW` monitoring of operational databases; Oracle callout stays P2. |
| Q9 | Concurrent fragments | Continuous reconciliation replaces the staging buffer. |
| Q10 | Iceberg | REST catalog proxy in P1; whole-commit verdicts; HTTP 400 on rejection. |
| Q11 | Deletions | `STRICT` and `EVENTUAL` levels; erosion reported, never auto-fixed. |
| Q12 | Generalization defaults | None; stewards opt in per column. |
| Q13 | License | MIT. |
| Q14 | l-diversity | Out of scope for v3; revisit after P1. |

---

## 13. Remaining Open Items

| ID | Item | Proposed default |
| :--- | :--- | :--- |
| O1 | GitHub repository visibility at creation | Private until the owner makes it public |
| O2 | Default `stage1.cross_check` sampling rate | 0.01 in production; `always` in tests |
| O3 | Default for DuckDB clustered writes | Off; revisit after the P0 benchmark |
| O4 | Default reconciler period in addition to per-commit triggers | 5 s |

---

## Appendix A: Evidence Baseline

Measured results committed in `privacy_drift` (Python prototype, local disk):

| Dataset | Source file | History / stream | Full scan | Hybrid prototype | Speed-up | FN / FP | Trie memory |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| NYC TLC Yellow Taxi, d = 7 | `benchmark_multimillion_real_results.json` | 2,371,699 / 592,925 rows; 20 Parquet files, 7.07 MB | 3,207.62 ms (5.41 us/row) | 2,399.59 ms (4.05 us/row, 247,094 rows/s); build 13,979.71 ms | 1.34x | 0 / 0 | 270.76 MB (558,450 classes, 1,182,962 nodes) |
| UCI Diabetes 130-US | `benchmark_full_scale_results.json` | 101,766 encounters | 390.2 ms | 195.17 ms; build 575.03 ms | 2.0x | 0 / 0 | 8.36 MB |
| Adult, Clinical, PaySim (550-row streams, 50 injected spoofs) | `spatial_trie_cross_dataset_results.json` | 7,500 history each | 6.49-11.01 ms | 1.65-3.12 ms | 3.5-3.7x | 0 / 0 | 1.1-2.8 MB |
| Same, subspace bounds alone | same | | | | | 47-50 of 50 spoofs missed | |

The NYC TLC ground truth flagged 257,116 of 592,925 stream rows (43.4%) as violations at k = 5.

**Inconsistencies in the demo material.** These should be corrected in the demo documents separately. This specification relies only on the committed result files above.
1. `PRESENTATION_THEORY_AND_SCRIPT.md` says the hybrid gate finishes in "2.39 milliseconds" with a "770x speedup". The result file and the slides show 2,399.59 ms and 1.34x. This looks like a milliseconds/seconds slip.
2. `THEORETICAL_FOUNDATIONS_HANDOUT.md` reports 24.2 ms vs 0.42 ms (57x) and 3.2 MB of memory. No committed result file reproduces these figures.
3. Trie memory is quoted variously as 3.2 MB, "under 18 MB" and about 14 MB (C++ estimate). The only measurement is 270.76 MB in CPython.
4. The slides label 4.05 us per row as "sub-microsecond". It is not.
5. The handout's decision rule marks a record unsafe when `c_total < 5 and c_hist = 0`. That misses classes with `c_hist` between 1 and k-1. The correct rule is `c_hist + c_adm < k`.
6. The handout's Theorem 5 notation chains `⟸` and `⟹` incorrectly. The corrected statement is in Section 4.6.
7. The handout states that Delta Lake records `[z_min, z_max]` per file. Delta records per-column minimum and maximum values; Z-ordering makes those ranges tight. Aegis derives Morton intervals from the per-column bounds (AEG-SPA-006).

## Appendix B: Traceability from Review Findings

| Finding (review of 2.3.0) | Addressed by |
| :--- | :--- |
| C1 Shared `<OOV>` counter admits singletons | AEG-NRM-008, PC-6, S2 |
| C2 Raw values stored, binned values checked | PC-3, AEG-NRM-005/006, S5 |
| C3 Rows counted instead of people | AEG-POL-003, AEG-PRO-006, AEG-IDX-004, S3 |
| C4 Deletions contradict monotonicity | I2, I3, AEG-DEL-001..003 |
| C5 Per-row filters split classes after counting | Section 4.5 Step G, AEG-GATE-001, S12 |
| C6 Stage 1 quarantined regardless of batch count | Section 4.5 Step F, AEG-SPA-008, S14 |
| C7 Trie update vs commit ordering | I2, AEG-CON-002, S6 |
| C8 Writers bypassing the gate | PC-1, AEG-ENF-001..004 |
| C9 Direct identifiers committed in clear | AEG-PII-001..007, S9, S10 |
| C10 Profiler misclassification passes silently | AEG-PRO-002/003, AEG-POL-009 |
| Hash map vs trie never justified | AEG-IDX-005 |
| Stage 1 role unclear; overlapping intervals; dead space | AEG-SPA-006/007, S13, S15 |
| Morton overflow for d = 5, 6 | Per-clique encoding, at most 48 bits (AEG-SPA-006) |
| Cliques cannot admit | Section 4.6, AEG-SPA-008 |
| Verdict acts as a membership oracle | AEG-ADV-001 |
| Ledger rewritable by insiders; PHI in ledger | AEG-AUD-002..004 |
| Snapshot is a privacy artifact | AEG-PER-005, Section 7.5 |
| Spool key management and ephemeral storage | AEG-FLT-002 |
| Timing defense ineffective over networks | AEG-ADV-006 |
| Unrealistic or contradictory performance and memory figures | Sections 7.1, 7.2, Appendix A |
| Safe Harbor and GDPR misstatements | AEG-PRO-008, Section 6.16 note |
| Oracle `extproc` process model | Section 5.2 M4, AEG-ADP-040 |
| Operational systems vs released data | Section 1.4, mode M5, AEG-MODE-005 |
| Delta cannot commit two tables atomically | AEG-ADP-002 |
| Adapter loads entire history into memory | Adapter contract (`open_snapshot` returns a reader), AEG-IDX-008 |
| No shadow mode | AEG-MODE-001..005 |
| Concurrency primitive and GIL unspecified | AEG-CON-003 |
| Snapshot recovery all-or-nothing | AEG-PER-004 |
| `fsync` and `Drop`-on-SIGTERM | AEG-PER-002/003 |
| Cross-table linkage | Section 3.4 |
| Reconciliation as a cohort-stuffing channel | AEG-ADV-005 |
| `ALL_OR_NOTHING` ambiguity | AEG-QUA-005 |
| No validation of `k`; policy change semantics | AEG-POL-002, AEG-POL-008 |
| Quarantine exposure | AEG-QUA-001..004 |
| Iceberg and PostgreSQL promised without adapters | AEG-ADP-021, AEG-ADP-050 |
| Schema signature computed but unused | AEG-SCH-003 |
| Targets below the measured baseline | Section 7.1 |
| Sensitive payload assumed non-identifying | AEG-POL-010 |
| Timing assertions in unit tests; weak fuzzing | Sections 10.2, 10.4 |
| Missing requirement IDs, phasing and acceptance criteria | Sections 0, 6, 11 |

## Appendix C: Example Policy

Generalization is shown on one column only, to illustrate the opt-in syntax.

```json
{
  "policy_version": "1.0.0",
  "status": "approved",
  "table": { "adapter": "duckdb", "database": "warehouse.duckdb", "name": "clinical_encounters" },
  "integration_mode": "SDK",
  "mode": "SHADOW",
  "enforcement": { "approved_by": null, "approved_at": null, "strict_enforcement": true },
  "k": 5,
  "subject_model": "ENTITY",
  "entity_key": "patient_token",
  "quasi_identifiers": [
    { "column": "sex", "type": "string", "normalize": { "case": "fold" } },
    { "column": "age", "type": "integer",
      "generalize": { "bin_width": 5, "origin": 0, "top_code": { "at": 90 } } },
    { "column": "zip_code", "type": "string", "normalize": { "zero_pad": 5 } },
    { "column": "admission_date", "type": "date" },
    { "column": "hours_per_week", "type": "integer" }
  ],
  "anchors": ["age", "zip_code"],
  "identifiers": [
    {
      "column": "patient_token",
      "form": "KEYED_TOKEN",
      "subject": true,
      "format": { "regex": "^pt_[0-9a-f]{32}$" },
      "tokenizer": "hospital-tokenization-service",
      "key_custodian": "security-operations",
      "attested_by": "data.steward@example.org",
      "attested_at": "2026-10-15T09:00:00Z",
      "raw_patterns": "default"
    },
    { "column": "mrn", "form": "REMOVED" }
  ],
  "operational_columns": ["ingested_at", "etl_batch_id", "_aegis_batch_id"],
  "sensitive_columns": ["diagnosis_code", "lab_result"],
  "transaction_mode": "ROW_LEVEL_SPLIT",
  "all_or_nothing_action": "QUARANTINE",
  "quarantine": { "mode": "AUGMENTED", "namespace": "aegis_quarantine", "retention_days": 90 },
  "deletion_consistency": "STRICT",
  "stage1": {
    "enabled": true,
    "cliques": [["age", "hours_per_week"], ["admission_date"]],
    "cross_check": { "mode": "sampled", "rate": 0.01 },
    "cluster_writes": false
  },
  "limits": { "max_memory_mb": 512, "spool_max_mb": 4096 },
  "snapshot": { "interval_seconds": 60, "every_admitted_rows": 100000 }
}
```

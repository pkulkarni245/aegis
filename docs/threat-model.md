# Aegis Threat Model and Assumptions

This document defines the security assets, adversary capabilities, failure models, operational assumptions, and boundary limitations for Aegis per Section 3 and Section 4 of the Aegis Specification.

---

## 1. Protected Assets

1. **Subjects' Identities in Protected Tables**:
   The primary asset is the anonymity of individuals whose data is stored in protected tables. The system ensures that no combination of quasi-identifiers isolates a subject below the threshold $k$.
2. **Quarantine Store and Emergency Spool**:
   Rows held in the quarantine store or encrypted emergency spool represent cohorts that currently fail $k$-anonymity. These are the most re-identifiable records handled by the system and require elevated access controls and encryption.
3. **Internal State**:
   Aegis state artifacts, including prefix trie snapshots (which represent full frequency distributions of quasi-identifier tuples), the tamper-evident audit ledger, runtime logs, and Prometheus metrics.

---

## 2. Adversaries and Failure Modes

| ID | Threat Source | Adversary Capability | Primary Control |
| :--- | :--- | :--- | :--- |
| ADV-1 | External Linker | Reads the protected table and links it with auxiliary external data | Invariant I1 (Admission Safety with threshold $k$) |
| ADV-2 | Compromised Data Provider | Injects $k-1$ decoy records matching a target individual (cohort stuffing) | Provenance tracking, rate/burst controls (AEG-ADV-003..005) |
| ADV-3 | Verdict Observer | Submits probe records to observe admission/quarantine verdicts or timing | Verdict visibility scoping (AEG-ADV-001), constant-time bounds |
| ADV-4 | Insider with Storage Access | Directly modifies quarantine records, state files, or the audit log | Cryptographic ledger chaining (AEG-AUD), encrypted spool |
| ADV-5 | Bypass Writer | Writes records directly to the protected table without passing through Aegis | Storage permissions, strict enforcement checking (AEG-ENF) |
| FAIL-1 | Upstream Scrubbing Failure | Pipeline errors transmit raw direct identifiers in declared token columns | Automated scrub verification regexes (AEG-PII-004..006) |

### Out of Scope
The following threats are outside Aegis's operational boundaries:
- Adversaries with read access to upstream raw data sources before ingestion.
- Adversaries with direct read access to host process memory or kernel memory.
- Denial of service attacks conducted by flooding the gate with valid or invalid traffic.

---

## 3. Fundamental Assumptions

* **AS-1 (Enforcement Point Exclusivity)**:
  All write traffic directed to the protected table passes through an authorized Aegis enforcement point. Storage-layer permissions grant write access exclusively to the Aegis service identity (AEG-ENF-001).
* **AS-2 (Steward Authorization)**:
  Privacy policies are authored, attested, and approved by human data stewards. Profiling tools propose candidate policies but cannot approve them for enforcement.
* **AS-3 (Upstream Direct Identifier Scrubbing)**:
  Direct identifiers (names, government numbers, raw account IDs) are scrubbed or tokenized upstream. Stored formats are declared truthfully. Aegis verifies pattern absence and formatting rules, but does not verify key ownership.
* **AS-4 (Entity Token Stability)**:
  For `ENTITY` subject models, subject tokens are stable and uniquely identify a single individual across multiple events.
* **AS-5 (Monotonic Watermarks)**:
  The underlying storage system provides a monotonically increasing commit sequence or timestamp usable as an exact consistency watermark.

---

## 4. Known Limits of k-Anonymity

Aegis enforces syntactic $k$-anonymity. The following limitations of the $k$-anonymity model are acknowledged:
- **Homogeneity and Background Knowledge**: If all $k$ members of an equivalence class share the same sensitive attribute value (for example, all have the same diagnosis), the sensitive value is disclosed even though identity is protected. ($l$-diversity addresses this and is planned for future extensions).
- **Composition Across Tables**: Two tables that are independently $k$-anonymous can disclose identity if joined on overlapping quasi-identifiers or surrogate keys. Aegis guarantees Invariant I1 per protected table only.
- **The $n-1$ Attack**: An adversary controlling $k-1$ records within a class can isolate the single remaining subject.

---

## 5. Correctness Invariants and Preconditions

### 5.1 Invariants

* **Invariant I1 (Admission Safety)**:
  For every batch $B$ evaluated at watermark $W$, and admitted subset $A \subseteq B$:
  $$\forall t \text{ with at least one row in } A: \quad c_{\text{hist}}^W(t) + c_{\text{adm}}(t) \ge k$$
* **Invariant I2 (Trie Lower Bound)**:
  The in-memory prefix trie count never exceeds true durable storage count: $\text{trie\_count}(t) \le c_{\text{hist}}^W(t)$. Increments are applied only after storage commits succeed.
* **Invariant I3 (Erosion Monitoring)**:
  Deletions from the protected table that reduce an admitted class below $k$ are detected and logged as erosion events within bounded time.
* **Invariant I4 (Fail Closed)**:
  If a verdict cannot be soundly determined under preconditions PC-1..PC-7, the candidate rows are never written to the protected table. Rows are redirected to quarantine (if row-specific) or the emergency spool (if engine-level fault).

### 5.2 Preconditions (PC-1 through PC-7)

1. **PC-1**: All writes to the protected table pass through an Aegis enforcement point.
2. **PC-2**: Stage 2 never overestimates historical class counts.
3. **PC-3**: Data values written to storage are identical to the evaluated normalized and generalized values.
4. **PC-4**: Normalization and generalization are deterministic and uniform across baseline loading, hydration, and stream evaluation.
5. **PC-5**: Trie, snapshots, and batch evaluation share the identical policy hash and schema signature.
6. **PC-6**: Class keys are exact representations without lossy compression or collisions.
7. **PC-7**: Stage 1 spatial bounds strictly over-cover storage data, guaranteeing zero false negatives on void space determination.

# Zero-I/O Admission Control for Real-Time Lakehouse Privacy: The Aegis Architecture

**Author**: [Pavan Kulkarni](https://pavankulkarni.com)  
**Software Artifact**: [https://github.com/pkulkarni245/aegis](https://github.com/pkulkarni245/aegis) (Release `v0.2.0`, MIT License)  
**Date**: October 2026  

---

## Abstract

Enterprise analytical data lakehouses built on open table formats such as Apache Iceberg <sup>[12]</sup> and Delta Lake <sup>[11]</sup> continuously ingest streaming micro-batches into publication-boundary tables that must maintain statutory $k$-anonymity <sup>[1, 2, 3]</sup> for secondary research, clinical epidemiology, and longitudinal analytics. While initial historical snapshots are scrubbed and audited prior to release, subsequent incremental appends and regulatory record erasures induce *privacy drift*: arriving low-multiplicity cohorts enter durable storage before reaching threshold $k$ (*admission drift*)—creating an immediate re-identification exposure window—or deletions erode previously compliant equivalence classes below $k$ (*retraction erosion*). Enforcing $k$-anonymity at stream commit time via full table scans over remote Parquet files incurs $O(\vert D_W \vert)$ network I/O, violating streaming ingestion latency budgets. Conversely, maintaining flat in-memory exact hash maps yields zero storage I/O at commit time but incurs high memory footprint ($128\text{--}154\text{ B/class}$) and requires expensive full-table scans for hierarchical prefix rollups and retraction audits.

In this paper, we first establish four formal impossibility and negative results demonstrating why native lakehouse metadata structures and approximate summaries cannot serve as sound commit-time privacy gates. Specifically, we prove that: (1) sub-linear probabilistic sketches suffer an unavoidable trade-off between semantic inversion (overestimating sketches admit novel singletons, $FN > 0$) and utility collapse (conservative fail-closed summaries have additive error $\sigma \approx N/m \gg k$, rejecting $\approx 100\%$ of compliant batches); (2) analytical Fréchet-Hoeffding copula lower bounds <sup>[24, 25, 43]</sup> degenerate identically to zero ($\mathcal{L} \equiv 0$) in sparse quasi-identifier spaces where $\sum_{i=1}^d (1 - P(A_i)) \ge 1$; (3) 1D Morton (Z-order) bounding intervals <sup>[26]</sup> suffer exponential dead-space inflation ($\rho \le \mathcal{O}(N \cdot 2^{-(B-1)d})$), which Aegis resolves through exact axis-aligned box refinement; and (4) negative spatial bounds soundly prove historical absence ($c_{\text{hist}}^W(t) = 0$).

To resolve these challenges, we present **Aegis**, an inline admission control engine that enforces commit-time $k$-anonymity with zero historical storage reads. Aegis couples a **Stage 1 Subspace Morton Void Gate**—which partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \le 3$) over monotone generalized file bounds $[g(\min_f), g(\max_f)]$ with exact Cartesian box refinement—with an authoritative **Stage 2 Cardinality-Ordered Adaptive Prefix Trie** (`SpatialTrie`). By exploiting prefix sharing across correlated attributes, `SpatialTrie` reduces memory consumption by $45.7\%\text{--}58.0\%$ ($35.01\text{--}64.51\text{ B/class}$) over flat hash maps, keeping multi-million-row equivalence class spaces resident in CPU cache while enabling $O(d)$ hierarchical prefix rollups and retraction audits. The engine is governed by optimistic concurrency control (OCC) watermark verification, an asymmetric crash-safe state transition rule (*Increment-After-Commit* for admissions, *Decrement-Before-Commit* for retractions) guaranteeing $\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$ across arbitrary process crashes, and an AES-256-GCM encrypted snapshot lifecycle paired with isolated durable quarantine and deterministic reconciliation. Evaluated across real and synthetic datasets on a 16-vCPU AMD EPYC server, Aegis constructs baseline indexes in $0.064\text{--}0.117\text{ s}$, evaluates 1,000-row micro-batch commits at $1.65\text{ ms}$ p99 latency with zero historical storage I/O ($1,967\times$ lower latency than full table scans), scales to $5.78 \times 10^6\text{ rows/s}$ across 16 threads, and survives a 5,000,000-row fault-injected streaming soak test across 199 crash restarts and 499 write faults with zero compliance slips, a flat steady-state memory RSS plateau ($6.25\%$ baseline variance, $+6.6\%$ peak span), and 100% cold-start index parity.

**Index Terms**—$k$-anonymity, privacy drift, data lakehouses, Apache Iceberg, Delta Lake, space-filling curves, Morton Z-order, prefix tries, admission control, optimistic concurrency control.

---

## 1. Introduction

### 1.1 The Privacy Drift Problem in Incremental Analytical Storage

Modern data platforms increasingly consolidate analytical workloads onto cloud data lakehouses—such as Apache Iceberg <sup>[12]</sup>, Delta Lake <sup>[11]</sup>, and embedded columnar engines like DuckDB <sup>[14]</sup>—that layer ACID snapshot isolation over immutable Apache Parquet <sup>[13]</sup> files in disaggregated object storage. When datasets containing personal records are published to secondary research schemas, epidemiological registries, or cross-organizational analytics tables, statutory frameworks mandate that no individual record can be singled out via quasi-identifying attributes. Under the HIPAA Privacy Rule (45 CFR § 164.514 Safe Harbor and Expert Determination) <sup>[15]</sup>, GDPR Recital 26 <sup>[16]</sup>, and CMS cell-suppression standards <sup>[17]</sup>, published microdata tables must satisfy syntactic equivalence-class multiplicity constraints, canonically formalized by Samarati and Sweeney as **$k$-anonymity** <sup>[1, 2, 3]</sup>. While statutory regulations do not prescribe the literal terminology "$k$-anonymity", regulatory enforcement operationalizes equivalence-class protections (e.g., CMS cell suppression mandates minimum cell counts $k \ge 11$, and HIPAA Expert Determination requires demonstrating very small risk of individual re-identification through small equivalence classes). Every record $r$ in a published table $D$ must be indistinguishable from at least $k-1$ other records along its quasi-identifier projection $\pi_Q(r)$.

Classical $k$-anonymity algorithms—including full-domain generalization (Incognito <sup>[6]</sup>), multidimensional kd-tree partitioning (Mondrian <sup>[5]</sup>), and extensions for attribute disclosure ($\ell$-diversity <sup>[7]</sup> and $t$-closeness <sup>[8]</sup>)—were designed for a **static, single-release publishing model**. Under this model, a data curator extracts a finite snapshot $D_0$, executes an offline global partitioning and generalization pass to ensure $\forall t \in D_0, c_{D_0}(t) \ge k$, and publishes the resulting static table.

Production lakehouses, however, do not operate as static archives. Once a baseline table $D_W$ is certified as $k$-anonymous at catalog watermark $W$, it is continuously mutated by two concurrent operational streams:
1. **Incremental Micro-Batch Appends ($\Delta D^+$)**: Streaming ingestion pipelines (e.g., Apache Spark Structured Streaming, Flink, or Kafka Connect) commit micro-batches of $10^1$ to $10^4$ records every few seconds.
2. **Regulatory Record Retractions ($\Delta D^-$)**: Subjects exercise statutory deletion rights (e.g., GDPR Article 17 Right to Erasure <sup>[16]</sup> or HIPAA consent revocation), removing specific rows from the published table.

We define **Privacy Drift** as the transition of a previously compliant table state $D_W$ (where $\forall t \in D_W, c_{D_W}(t) \ge k$) into a non-compliant post-commit state $D_{W+1} = (D_W \setminus \Delta D^-) \cup \Delta D^+$ containing at least one exposed equivalence class $t^*$ such that $1 \le c_{D_{W+1}}(t^*) < k$. As illustrated in Figure 1(b), privacy drift manifests through two distinct operational vectors:
- **Admission Drift**: An incoming micro-batch $\Delta D^+$ contains a cohort $t^*$ whose local batch multiplicity is below the threshold ($1 \le c_{\Delta}(t^*) < k$). If $t^*$ maps to an already dense historical equivalence class ($c_{D_W}(t^*) \ge k$), admitting it is completely safe because $c_{D_{W+1}}(t^*) \ge k + 1$. Conversely, if $t^*$ represents a novel outlier ($c_{D_W}(t^*) = 0$, such as an 88-year-old patient in a rural ZIP code <sup>[4]</sup>) or an under-saturated historical cohort ($c_{D_W}(t^*) + c_{\Delta}(t^*) < k$), committing $\Delta D^+$ immediately exposes the individual in cleartext Parquet storage.
- **Retraction Erosion**: An equivalence class $t$ that was lawfully admitted at watermark $W$ with multiplicity $c_{D_W}(t) = k$ experiences $c_{\text{del}}(t) \ge 1$ deletions in $\Delta D^-$, reducing its post-commit population to $k - c_{\text{del}}(t) < k$ and retroactively exposing the remaining subjects in that cohort.

![Figure 1: The Aggregation Barrier vs. Disaggregated Lakehouse Microdata Admission Control](figures/fig1_aggregation_barrier_and_drift.png)
*Figure 1: Contrast between (a) statistical reporting engines where an aggregation barrier absorbs estimation variance, and (b) disaggregated lakehouse microdata tables where incremental appends ($\Delta D^+$) and erasures ($\Delta D^-$) directly expose sub-$k$ cohorts to external linkage attacks. Vector source: [`fig1_aggregation_barrier_and_drift.svg`](figures/fig1_aggregation_barrier_and_drift.svg).*

### 1.2 The Aggregation Barrier: Why Differential Privacy and Noisy Sketches Do Not Substitute for Microdata Gating

A critical foundational question is why publication-boundary lakehouse tables require exact syntactic admission control rather than Differential Privacy ($\epsilon, \delta$-DP) <sup>[9, 10]</sup> or approximate cardinality sketches such as HyperLogLog++ (HLL++) <sup>[20, 21]</sup>. Indeed, commercial analytics systems such as Google Analytics 4 (GA4) and SQL differential privacy proxies (e.g., Chorus <sup>[37]</sup>) rely on HLL++ sketches or Laplace mechanisms to enforce privacy thresholds.

The distinction lies in the presence or absence of an **Aggregation Barrier**, summarized in Table 1 and depicted in Figure 1(a). In statistical query engines, raw user records remain locked behind an aggregation barrier; the consumer receives only a scalar aggregate (e.g., *"51 unique users"*). If an HLL++ sketch overestimates a true cohort of 47 users as 51 and releases the statistic above a threshold of $k=50$, the analyst merely observes the noisy scalar integer 51. The underlying 47 records—and their quasi-identifier tuples—never cross the barrier, rendering external record linkage structurally impossible.

**Table 1: Architectural Contrast Between Aggregate Reporting Engines and Lakehouse Microdata Gates**

| Architectural Property | Statistical Reporting Engine (e.g., GA4 / SQL DP <sup>[21, 37]</sup>) | Disaggregated Lakehouse Microdata Gate (Aegis) |
| :--- | :--- | :--- |
| **Object Behind the Gate** | Aggregate scalar metric (e.g., `"51 unique users"`) | Individual row-level microdata tuple in cleartext |
| **Gating Mechanism** | Post-aggregation reporting threshold ($\hat{N} \ge k$) | Pre-commit storage admission control ($c_{\text{hist}}^W(t) + c_{\text{adm}}(t) \ge k$) |
| **Storage Destination** | Ephemeral dashboard view or noisy scalar query result | Immutable Parquet data file committed to S3 / GCS / ADLS |
| **Downstream Workload** | Summary chart visualization | Ad-hoc SQL joins, longitudinal cohort tracking, ML feature pipelines |
| **Impact of $+4$ Overestimation** | Dashboard displays `"51"` for a true cohort of $47$ | Uncovered singleton ($c_{\text{hist}}=0, c_{\text{adm}}=1$) written to published table |
| **External Linkage Risk** | **Zero** (raw quasi-identifier tuples never leave internal storage) | **Deterministic re-identification** via voter rolls <sup>[4]</sup> or public registries <sup>[41]</sup> |
| **Statutory Liability Model** | Commercial tolerance for bounded statistical variance | **Strict zero-singleton liability** (HIPAA § 164.514 <sup>[15]</sup>, GDPR Recital 26 <sup>[16]</sup>) |

In contrast, a publication-boundary lakehouse table has **no aggregation barrier**: its explicit purpose is to expose row-level microdata (where direct identifiers have been scrubbed or tokenized, leaving normalized quasi-identifiers and sensitive clinical or financial payloads) so data scientists can execute longitudinal joins and train row-level models. Perturbing individual categorical attributes (e.g., randomly flipping ICD-9 diagnosis codes or ZIP prefixes via local randomized response) destroys clinical validity and referential integrity. Consequently, the admission gate is binary: a candidate row is either committed to the visible table snapshot or held back in an isolated quarantine store until sufficient sibling records arrive to satisfy $k$. If an approximate estimator overestimates $c_{\text{hist}}^W(t)$ by even a few counts, a unique individual is permanently written into an immutable Parquet file on object storage.

### 1.3 Limitations of Existing Enforcement Paradigms

Existing mechanisms fail to prevent privacy drift in streaming lakehouses for fundamental algorithmic or systems reasons (Table 2):
1. **Post-Hoc Scheduled Batch Audits**: Running nightly Spark `GROUP BY` jobs leaves a multi-hour **Exposure Window** during which non-compliant records committed by streaming writers are live and queryable by downstream consumers.
2. **Commit-Time Full Table Scans (FTS)**: Executing `SELECT q_1..q_d, COUNT(*) FROM table GROUP BY ...` before every commit requires scanning all $M$ historical Parquet files across object storage. On a 2.96-million-row NYC TLC table <sup>[40]</sup>, even a local SSD scan requires $3,207.62\text{ ms}$ per commit; over S3/GCS with $50\text{--}150\text{ ms}$ HTTP `GET` latencies, commit times degrade to seconds or minutes, stalling streaming pipelines.
3. **Static Multidimensional Partitioning (Mondrian <sup>[5]</sup>)**: Static kd-tree cuts cannot absorb arbitrary streaming appends without re-partitioning and rewriting historical Parquet files, violating the append-only immutability model of open table formats.
4. **Streaming Sliding-Window Generalization (CASTLE <sup>[31]</sup>)**: Prior streaming anonymizers buffer incoming tuples in volatile memory for a delay window and dynamically widen generalization intervals per cluster. As we show in Section 5.2 (ADR 0003), volatile holding windows lose acknowledged data on process crash, introduce ACK-timing side-channels, and produce inconsistent schema generalizations across micro-batches.

**Table 2: Taxonomy of Candidate Commit-Time Privacy Gating Paradigms**

| Enforcement Paradigm | Commit I/O | False Negatives ($FN$) | False Positives ($FP$) | Primary Trade-Off / Failure Mode in Disaggregated Lakehouses |
| :--- | :---: | :---: | :---: | :--- |
| **Full Table Scan (`GROUP BY`)** | $O(\vert D_W \vert)$ | $0.0\%$ | $0.0\%$ | Prohibitive S3/Parquet scan latency ($>3\text{ s}$ local, minutes on cloud object storage) |
| **1D Manifest Min/Max (MaxEnt)** | $0\text{ B}$ | $0.0\%$ | $100.0\%$ | Ignores cross-column mutual information; overestimates state space by up to $2,697\times$ |
| **Bloom / Cuckoo / Count-Min <sup>[18, 19, 23]</sup>** | $0\text{ B}$ | $>0.0\%$ (Unsafe) | $0.0\%$ | One-sided hash collision overestimation admits novel singletons (Theorem 1) |
| **Fail-Closed Sketches (Misra-Gries / $\hat{c}-3\sigma$)** | $0\text{ B}$ | $0.0\%$ | $\approx 100.0\%$ | Additive error quantum $\sigma \approx N/m \gg k=5$ forces lower bound to 0, destroying utility |
| **Fréchet-Hoeffding Copulas <sup>[24, 25]</sup>** | $0\text{ B}$ | $0.0\%$ | $100.0\%$ | Lower bound collapses identically to $\mathcal{L} \equiv 0$ in sparse spaces (Theorem 2) |
| **Morton Bounds Alone (No Box Refinement)** | $0\text{ B}$ | $94\%\text{--}100\%$ (Unsafe) | $0.0\%$ | Dead-space inflation $\rho = \mathcal{O}(N \cdot 2^{-(B-1)d})$ permits Cartesian spoofing (Theorem 4) |
| **Exact In-Memory Hash Map (`AHashMap`)** | $0\text{ B}$ | $0.0\%$ | $0.0\%$ | High memory footprint ($128\text{--}154\text{ B/class}$); $O(|U|)$ full scan for prefix rollups and retraction audits |
| **Aegis Dual-Stage Spatial-Trie** | **$0\text{ B}$** | **$0.0\%$ (Proven)** | **$0.0\%$** | **Exact admission safety (Invariant I1) with $45.7\%\text{--}58.0\%$ memory compression ($35.01\text{--}64.51\text{ B/class}$) and $O(d)$ prefix agility** |

### 1.4 Contributions

This paper makes four primary contributions:
1. **Formal Impossibility and Negative Results for Metadata-Only Gating ($\S 3$)**: We formulate and prove four theorems characterizing the behavior of database metadata structures under $k$-anonymity admission control: *Sketch Semantic Inversion and Utility Collapse* (Theorem 1), *Fréchet-Hoeffding Copula Lower-Bound Collapse* (Theorem 2), *Morton Negative-Space Soundness* (Theorem 3), and *Morton Dead-Space Inflation* (Theorem 4). We validate each theorem empirically across demographic, clinical, financial, and mobility benchmarks.
2. **Dual-Stage Spatial-Trie Index Architecture ($\S 4$)**: Based on *Subspace Projection Monotonicity* (Lemma 2), we design a two-stage evaluation engine in Rust (`crates/aegis-core`). Stage 1 partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \le 3$) and queries monotone generalized file bounds $[g(\min_f), g(\max_f)]$ with exact Cartesian box refinement to prove $c_{\text{hist}}^W(t) = 0$. Stage 2 maintains exact equivalence-class frequencies in a cardinality-ordered adaptive prefix trie (`SpatialTrie`). Compared to exact in-memory hash maps (`AHashMap`), `SpatialTrie` reduces memory consumption by $45.7\%	ext{--}58.0\%$ ($35.01	ext{--}64.51	ext{ B/class}$) and enables $O(d)$ hierarchical prefix rollups and retraction audits.
3. **Crash-Safe Watermark Commit Protocol and Quarantine Lifecycle ($\S 5$)**: We formalize a correctness model (Invariants I1–I4 under Preconditions PC-1–PC-7) featuring an asymmetric state transition rule (*Increment-After-Commit* for admissions, *Decrement-Before-Commit* for deletions) that guarantees $\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$ across arbitrary process crash states (Theorem 5). We further design an AES-256-GCM encrypted quarantine store, an idempotent background reconciler that promotes delayed cohorts via deterministic content-addressed batch IDs (`release-<sha256>`), a SHA-256 hash-chained and Ed25519-signed audit ledger, and active defenses against Sybil cohort stuffing and timing side-channels.
4. **Multi-Engine Implementation and Empirical Evaluation ($\S 6	ext{--}\S 8$)**: To the best of our knowledge, Aegis is the first system to unify spatial void proving, adaptive prefix indexing, and crash-safe watermark commit protocols for lakehouse privacy admission control. We implement Aegis across DuckDB, Delta Lake, Oracle, and an Apache Iceberg REST Catalog proxy. On a 16-vCPU AMD EPYC server, Aegis achieves $0.104	ext{ s}$ index build time on NYC TLC data, $1.65	ext{ ms}$ p99 evaluation latency for 1,000-row batches ($78.8	imes$ lower tail latency than burstable cloud vCPUs), $5.78 	imes 10^6	ext{ rows/s}$ concurrent throughput, and 100% state parity across a 5,000,000-row soak test with 199 crash restarts and 499 injected write faults.

---

## 2. Preliminaries, System Model, and Threat Model

### 2.1 Schema Classification, Normalization, and Write-Through Generalization

Let a protected publication-boundary table $D$ be defined over a relational schema $\mathcal{S} = (\mathcal{I}_{\text{dir}}, Q, S_{\text{sens}}, \mathcal{A}_{\text{ign}})$, where every column is explicitly classified in a steward-attested policy document (`python/aegis/policy.py`):
1. **Direct Identifiers ($\mathcal{I}_{\text{dir}}$)**: Attributes that uniquely identify a person on their own (e.g., full name, SSN, MRN, email, credit card number). Because Aegis operates on publication-boundary tables, direct identifiers must be scrubbed upstream prior to admission. Each column $c \in \mathcal{I}_{\text{dir}}$ declares its stored representation form: `REMOVED`, `KEYED_TOKEN` (pseudonymous HMAC/PRF token), `MASKED`, `UNKEYED_HASH`, or `RAW`. In `ENFORCE` mode, Aegis refuses policies declaring `RAW` or `UNKEYED_HASH` (vulnerable to dictionary precomputation) and scans every incoming batch using compiled regular expressions and Luhn checksum validators (`AEG-PII-004..006`) to catch upstream scrubbing failures (`FAIL-1`).
2. **Quasi-Identifiers ($Q = (q_1, q_2, \dots, q_d)$)**: An ordered tuple of $d$ attributes with domains $\mathcal{D}_1, \dots, \mathcal{D}_d$ that can be linked with auxiliary external records <sup>[4]</sup>.
3. **Sensitive Attributes ($S_{\text{sens}}$)** and **Ignored Metadata ($\mathcal{A}_{\text{ign}}$)**: Payload attributes (e.g., ICD-9 diagnosis, salary) and operational metadata.

**Canonical Normalization and Monotone Generalization**:
To prevent representational discrepancies where equivalent values are counted as distinct classes (or vice versa), every raw quasi-identifier value $r.q_i$ undergoes a two-stage deterministic transformation before evaluation (`crates/aegis-core/src/normalize.rs` and `generalize.rs`):
- *Normalization ($\nu_i$)*: Canonicalizes strings via Unicode NFC normalization and whitespace trimming, maps IEEE 754 negative zero (`-0.0`) to canonical `0.0`, rejects `NaN`/`Inf`, and normalizes timestamps to UTC epoch integer units.
- *Generalization ($g_i$)*: Applies an optional, policy-declared Domain Generalization Hierarchy (DGH) mapping <sup>[2, 3, 34]</sup>—such as numeric interval binning $b_w(x) = \lfloor x / w \rfloor \cdot w$, prefix truncation (e.g., 5-digit ZIP to 3-digit prefix, ICD-9 code to 3-digit chapter), or calendar truncation. When no generalization rule is declared for $q_i$, $g_i$ is the identity map. Every numeric and temporal generalization function $g_i$ is required to be **monotone non-decreasing**:

$$
\forall x, y \in \mathcal{D}_i: \quad x \le y \implies g_i(\nu_i(x)) \le g_i(\nu_i(y)) \tag{1}
$$

The **class key** of a row $r$ is the generalized tuple $g(r) = (g_1(\nu_1(r.q_1)), \dots, g_d(\nu_d(r.q_d))) \in \Omega_Q$. Under the **Write-Through Principle (Precondition PC-3)**, the values written to durable storage in the protected table are the exact normalized and generalized values $g(r)$ evaluated by the gate. Checking generalized values while writing raw ungeneralized values to storage would allow an adversary to bypass $k$-anonymity by reading the raw columns directly.

**Snapshot Differencing, Operational Workloads, and Publication Boundary Scope**:
Aegis functions as an inline admission gate guaranteeing **per-snapshot $k$-anonymity** for every committed table state $D_W$.
1. *Lakehouse Operations (`UPDATE`, `MERGE`, and `OPTIMIZE`)*: Standard lakehouse operations are fully supported within this transactional model. An `UPDATE` or `MERGE` operation is evaluated as an atomic composite pair: a retraction of the old tuple representation (Step I Decrement-Before-Commit) followed by an admission evaluation of the updated tuple (Step H Increment-After-Commit). Physical file rewrites (`OPTIMIZE`, compaction, or clustering) are idempotent metadata reorganizations: because they preserve row content, they alter file bounding boxes in Stage 1 but leave Stage 2 equivalence-class counts and watermark sequence counters strictly unchanged.
2. *Publication Boundary Scope and Differential Attacks*: If an external adversary possessed continuous, real-time read access to raw lakehouse transaction feeds (e.g., Iceberg commit manifests or Delta CDF logs) at single-micro-batch granularity, computing consecutive differences $\Delta D_W = D_W \setminus D_{W-1}$ could isolate admitted cohorts. In production deployments, publication-boundary tables decouple internal real-time streaming admission from external release cadences: while Aegis guarantees that every committed snapshot $D_W$ is $k$-anonymous in its entirety, external secondary researchers query vacuumed, coalesced periodic releases (or query views with release coalescing) rather than observing raw per-micro-batch transaction feeds.

### 2.2 Subject Multiplicity Models: `ENTITY` vs. `EVENT`

A subtle flaw in naive streaming $k$-anonymity implementations is conflating *row multiplicity* with *person multiplicity*. If a single patient with a rare demographic profile visits a clinic $k=5$ times within a micro-batch, counting rows would compute $c_{\Delta}(t) = 5 \ge k$ and admit all 5 records—exposing that single individual across 5 rows.

To prevent longitudinal self-satisfaction, Aegis formalizes two explicit counting models:
1. **`ENTITY` Subject Model (Default when a pseudonymous subject token exists)**: Each row $r$ carries a stable pseudonymous subject key $e(r)$ (e.g., `TOK-9A8B7C6D`, hashed internally via XXH3 to a 128-bit identifier, where collision probability across $10^9$ entities is $< 10^{-20}$). Under `ENTITY` mode, `EntityBookkeeper` (`crates/aegis-core/src/entity.rs`) tracks `(entity_id, leaf_id) -> count`, so memory consumption scales with the number of distinct `(entity, class)` pairs rather than scalar class counts alone. For any equivalence class $t \in \Omega_Q$ in table state $D_W$ at watermark $W$, the historical multiplicity is the cardinality of distinct entities:

$$
c_{\text{hist}}^W(t) = \left| \left\{ e(r) \;\middle|\; r \in D_W \land g(r) = t \right\} \right| \tag{2}
$$

   Given an admitted subset $A \subseteq B$ of a candidate batch $B$, the incremental entity contribution is the count of *new* entities in $A$ not already counted in class $t$ of $D_W$:

$$
c_{\text{adm}}(t) = \left| \left\{ e(r) \;\middle|\; r \in A \land g(r) = t \right\} \setminus \left\{ e(r') \;\middle|\; r' \in D_W \land g(r') = t \right\} \right| \tag{3}
$$

   For a candidate micro-batch $B$, the *batch-internal multiplicity* is defined as $c_{\text{batch}}(t) = \left| \left\{ e(r) \;\middle|\; r \in B \land g(r) = t \right\} \right|$. Crucially, whenever $c_{\text{batch}}(t) \ge k$, the candidate batch is internally self-sufficient: $|E_{\text{hist}}(t) \cup E_{\text{batch}}(t)| \ge c_{\text{batch}}(t) \ge k$ holds unconditionally, allowing zero-I/O short-circuit admission (Algorithm 1 Step F.1) without consulting historical storage.

2. **`EVENT` Subject Model (Requires explicit steward attestation)**: When records represent independent non-linkable transactions without a longitudinal subject key, multiplicity counts rows: $c_{\text{hist}}^W(t) = |\{r \in D_W \mid g(r) = t\}|$ and $c_{\text{adm}}(t) = |\{r \in A \mid g(r) = t\}|$.

**Trajectory Linkage Scope**:
The `ENTITY` subject model guarantees that an equivalence class contains at least $k$ distinct pseudonymous individuals, preventing longitudinal self-satisfaction. Relational $k$-anonymity protects against row linkage against external voter or demographic registries. Cross-record trajectory linkage across distinct equivalence classes (e.g., tracking a user's movement across sequential locations) is a complementary threat addressed by trajectory privacy methods or token revocation, and out of scope for single-table relational admission.

### 2.3 Formal Correctness Model: Invariants I1–I4 and Preconditions PC-1–PC-7

Let $D_W$ denote the committed contents of the protected table at storage watermark $W$ (e.g., an Apache Iceberg `snapshot-id`, a Delta Lake `_delta_log` version integer, an Oracle System Change Number `SCN`, or an Aegis monotonic sequence counter in DuckDB). Aegis enforces four system invariants:

- **Invariant I1 (Admission Safety)**: For every candidate batch $B$ evaluated against watermark $W$ whose admitted partition $A \subseteq B$ is committed as the immediate successor version $W+1$:

$$
\forall t \in \{ g(r) \mid r \in A \}: \quad c_{\text{hist}}^W(t) + c_{\text{adm}}(t) \ge k \tag{4}
$$

- **Invariant I2 (Trie Lower-Bound Safety)**: At every point in real time—including immediately following an arbitrary OS crash, power loss, or storage write failure—the in-memory Stage 2 count $\mathtt{trie\_count}(t)$ never overestimates the durable storage count at watermark $W$:

$$
\forall t \in \Omega_Q: \quad \mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t) \tag{5}
$$

- **Invariant I3 (Bounded Erosion Detection)**: Any record deletion $\Delta D^-$ from the protected table that reduces an admitted equivalence class from $c_{\text{hist}}^W(t) \ge k$ to $1 \le c_{\text{hist}}^{W+1}(t) < k$ is deterministically detected and logged as a tamper-evident erosion event within a bounded detection interval (synchronously upon `retract()` execution, or within a configurable audit window $T_{	ext{audit}}$ during background reconciler passes).
- **Invariant I4 (Fail-Closed Operation)**: Whenever a cohort's compliance verdict cannot be soundly established under Preconditions PC-1 through PC-7, zero rows of that cohort are written to the protected table; records are diverted to the isolated quarantine store (for sub-$k$ or invalid rows) or the AES-256-GCM encrypted emergency spool (for engine or storage faults).

**Retraction Erosion Remediation and False-Positive Semantics**:
Invariant I3 guarantees bounded detection and cryptographic audit logging. When an authorized deletion reduces a class from $k$ to $k-1$, Aegis intentionally logs a tamper-evident audit alert rather than automatically cascade-deleting the remaining $k-1$ innocent rows. In clinical trials, epidemiological registries, and longitudinal healthcare databases, automatically deleting un-consented records of other patients creates silent data corruption and destroys longitudinal cohort integrity. Instead, Aegis surfaces the tamper-evident audit alert to data stewards, who can selectively re-generalize, suppress, or replenish the cohort via administrative intervention.
*Precision on False Positives ($FP$)*: In normal steady-state operation under PC-1–PC-7, Aegis guarantees $FP = 0.0\%$. In the rare event of an ungraceful crash prior to snapshot flush, Theorem 5's asymmetric mutation guarantees undercounting ($\mathtt{trie\_count} \le c_{\text{hist}}$). This undercount is strictly fail-closed: it may induce temporary, transient false quarantines for borderline classes until the next watermark advance or reconciliation pass restores exact counts, but it strictly prevents false admissions ($FN = 0$).

Invariant I1 holds provably if and only if Preconditions **PC-1 through PC-7** (Table 3) are maintained. If any precondition cannot be verified at runtime, Aegis refuses to execute in `ENFORCE` mode.

**Table 3: Explicit Correctness Preconditions and Threat Model Controls**

| ID | Formal Precondition / Threat Vector | System Enforcement Mechanism | Spec ID |
| :--- | :--- | :--- | :---: |
| **PC-1** | All writes to the protected table pass through an Aegis enforcement point (`ADV-5` bypass prevention). | Exclusive IAM/ACL storage write grants + watermark sequence audit (`aegis verify-index`). | `AEG-ENF-001..004` |
| **PC-2** | Stage 2 never overestimates historical counts ($\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$). | Increment-After-Commit on appends; Decrement-Before-Commit on deletions. | `AEG-CON-002`, `AEG-DEL-001` |
| **PC-3** | Stored values in $D_W$ are identical to the evaluated normalized/generalized values $g(r)$. | Write-Through execution: adapter commits the transformed Arrow `RecordBatch`. | `AEG-NRM-006` |
| **PC-4** | Normalization $\nu$ and generalization $g$ are deterministic across load, hydration, and stream evaluation. | Canonical Rust/Python normalizer with pinned policy hash and schema signature. | `AEG-NRM-001..007` |
| **PC-5** | In-memory trie, `.aegissnap` snapshots, and batch evaluation share the exact policy SHA-256 digest. | Cryptographic header verification on snapshot load and commit evaluation. | `AEG-POL-007` |
| **PC-6** | Class keys $g(r)$ are collision-free exact representations (no lossy hash buckets or shared OOV counters). | Bijective dictionary encoding per column; distinct OOV strings tracked by exact value. | `AEG-IDX-002..004` |
| **PC-7** | Stage 1 spatial bounds strictly over-cover all records in $D_W$ ($[g(\min_f), g(\max_f)]$). | Monotonicity of $g_i$ (Eq. 1) ensures $\forall r \in f, g_i(r.q_i) \in [g_i(\min_f), g_i(\max_f)]$. | `AEG-SPA-004..006` |

### 2.4 Threat Model and Scope Boundaries

We consider six adversarial and operational threat sources:
- **`ADV-1` (External Record Linker)**: Possesses read access to the published table $D_W$ and auxiliary public datasets (e.g., voter registration lists <sup>[4]</sup>, paparazzi/mobility logs <sup>[41]</sup>). Neutralized by Invariant I1 ($c \ge k$).
- **`ADV-2` (Compromised Data Provider / Sybil Stuffer)**: Attempts to force premature release of a target singleton $t^*$ held in quarantine by injecting $k-1$ synthetic decoy records matching $t^*$. Mitigated by multi-source provenance diversity (`AEG-ADV-003`, requiring $\ge M$ distinct authenticated ingestion sources per cohort) and sliding-window per-source burst rate-limiting (`AEG-ADV-004`).
- **`ADV-3` (Verdict & Timing Side-Channel Observer)**: Submits probe batches to infer whether $t^*$ already exists in $D_W$ by observing admission verdicts or response-time differences between fast-path Stage 1 rejections and Stage 2 lookups. Mitigated by scoped verdict visibility (`AEG-ADV-001`) and a constant-time response floor (`AEG-ADV-006`).
- **`ADV-4` (Storage Insider)**: Attempts to tamper with quarantined rows, `.aegissnap` state files, or audit logs on disk. Mitigated by AES-256-GCM authenticated encryption and SHA-256 hash chaining with Ed25519 digital signatures (`AEG-AUD-001..004`).
- **`ADV-5` (Bypass Writer)** and **`FAIL-1` (Upstream Scrubbing Failure)**: Mitigated by storage ACL enforcement, watermark gap detection, and inline PII regex/Luhn scrubbing checks.

**Explicit Scope Boundaries of Syntactic $k$-Anonymity**: Aegis enforces syntactic $k$-anonymity on individual publication-boundary tables. Known theoretical limits of $k$-anonymity—specifically *homogeneity attacks* where all $k$ members of a class share an identical sensitive attribute value (addressed by $\ell$-diversity <sup>[7]</sup> and $t$-closeness <sup>[8]</sup>) and *cross-table composition attacks* <sup>[35]</sup> across independently published tables—are explicitly stated as boundaries of the $k$-anonymity model rather than obscured. As noted in Section 10, the Stage 2 leaf structure is designed to accommodate sensitive-value entropy counters for inline $\ell$-diversity in future extensions.

---

## 3. Theoretical Foundations and Impossibility Results for Metadata-Only Gating

Before introducing Aegis's dual-stage index, we establish why an inline admission gate cannot rely solely on the native metadata structures already maintained by modern lakehouse formats (manifest min/max statistics, Puffin probabilistic sketches <sup>[12, 22]</sup>, copula bounds <sup>[24, 25, 43]</sup>, or 1D Z-order file intervals <sup>[26]</sup>). Each negative result corresponds to a formal theorem verified across our experimental testbed and illustrated in Figure 2.

![Figure 2: Theoretical Failure Modes of Native Lakehouse Metadata in Pre-Commit Privacy Gating](figures/fig2_metadata_impossibility_regimes.png)
*Figure 2: Mathematical failure regimes of metadata-only gating: (a) Theorem 1 Theta sketch intersection variance ($\sigma = 12.03 \gg k=5$ at true count 1, with resolution quantum $1/\theta \approx 144.8$); (b) Theorem 2 Fréchet-Hoeffding lower-bound collapse ($\mathcal{L} \equiv 0$ for all $d \ge 2$); and (c) Theorem 4 Morton 1D dead-space inflation permitting Cartesian spoofs $x^*$ to land inside $[Z_{\min}, Z_{\max}]$. Vector source: [`fig2_metadata_impossibility_regimes.svg`](figures/fig2_metadata_impossibility_regimes.svg).*

### 3.1 Failure of 1D Manifest Bounds Under Cross-Column Correlation

Apache Iceberg manifests and Parquet footers store per-column minimum and maximum bounds $[L_i, U_i]$ and column distinct value counts $D_i = \text{NDV}(q_i)$. Under an information-theoretic Maximum Entropy (MaxEnt) independence assumption, the estimated number of active equivalence classes in a file of $N$ rows is bounded by the Cartesian product of 1D spans $V = \prod_{i=1}^d (U_i - L_i + 1)$ and 1D distinct counts $D_{\text{joint}} = \prod_{i=1}^d D_i$, yielding an average class multiplicity estimate:

$$
\hat{k}_{\text{MaxEnt}} = \frac{N}{\min(V, D_{\text{joint}})} \tag{6}
$$

In real-world datasets, quasi-identifiers exhibit strong mutual information $I(q_i; q_j) > 0$ (e.g., education level and age in census data <sup>[38]</sup>, or pickup and drop-off zones in mobility logs <sup>[40]</sup>). Consequently, the true active support $M_{\text{exact}} = |\{g(r) \mid r \in D_W\}|$ satisfies $M_{\text{exact}} \ll \prod_{i=1}^d D_i$. In our empirical evaluation on 32,561 UCI Adult Census records <sup>[38]</sup>, Cartesian multiplication overestimated the number of occupied cells by **$2,697\times$**, depressing $\hat{k}_{\text{MaxEnt}}$ to $0.05\text{--}0.12 \ll k=5$ and causing a **100.0% False Positive rejection rate** across all compliant batches. Conversely, replacing $\prod D_i$ with a composite tuple Theta sketch <sup>[22]</sup> over $\text{hash}(q_1, \dots, q_d)$ yields only the *mean* density $N / M_{\text{exact}}$, which masks isolated singletons ($k_{\text{actual}} = 1$) whenever they are batched alongside a large crowd ($N / M_{\text{exact}} \ge k$).

### 3.2 Theorem 1: Inadmissibility of Sub-Linear Probabilistic Sketches and Utility Collapse

A natural alternative is to embed membership or frequency sketches—Bloom filters <sup>[18]</sup>, Cuckoo filters <sup>[19]</sup>, Count-Min sketches <sup>[23]</sup>, or HyperLogLog++ / Theta sketches <sup>[20, 21, 22]</sup>—into Iceberg Puffin metadata files and query them at commit time to estimate $c_{\text{hist}}^W(t)$.

**Theorem 1 (Sketch Incompatibility, Semantic Inversion, and Utility Collapse).** *Let $\mathcal{S}$ be any sub-linear summary of size $m \ll |U|$ bits or registers with collision probability $\epsilon > 0$ or cardinality estimation standard error $\sigma > 0$. When deployed as an admission gate for incoming batches where local batch multiplicity $c_{	ext{adm}}(t) < k$:*
1. *Any unbiased or overestimating estimator (Bloom, Cuckoo, Count-Min, or raw Theta Horvitz-Thompson) incurs a strictly positive probability of compliance false negatives ($P(	ext{FN}_{	ext{gate}}) > 0$), admitting illegal singletons.*
2. *Any strictly underestimating or conservative lower-confidence estimator (Misra-Gries <sup>[44]</sup> or Theta lower confidence bound $\hat{c} - z_{\delta}\sigma$) avoids false negatives ($FN = 0$) but suffers additive error $\sigma = \Omega(N/m) \gg k$, forcing the lower bound to zero for almost all compliant classes and collapsing utility ($FP pprox 100\%$).*
*Consequently, any summary capable of sound admission control ($FN = 0$) without utility collapse ($FP < 1$) requires memory scaling with the active support $\Omega(|U|)$.*

*Proof.* Consider a novel singleton candidate record $r^* \in B$ with $g(r^*) = t^*$, batch multiplicity $c_{\text{adm}}(t^*) = 1$, and true historical multiplicity $c_{\text{hist}}^W(t^*) = 0$. For any privacy threshold $k \ge 2$, the post-commit multiplicity is $c_{\text{total}}(t^*) = 0 + 1 = 1 < k$, so admitting $r^*$ violates Invariant I1. We analyze the three classes of sub-linear sketches:
1. *Membership Filters (Bloom <sup>[18]</sup> and Cuckoo <sup>[19]</sup>)*: In standard database indexing, a filter false positive ($FP_{\text{filter}} > 0$) is benign, merely triggering a redundant disk read. In privacy admission control, the semantics are **inverted**: if a filter trained on historical classes with $c_{\text{hist}}^W(t) \ge k-1$ returns a membership false positive for $t^*$, the gate concludes $c_{\text{hist}}^W(t^*) \ge k-1$ and admits $r^*$ without historical peers. For a Bloom filter with $m$ bits, $n$ historical classes, and $h$ hash functions, or a Cuckoo filter with $b$-slot buckets and $f$-bit fingerprints:

$$
\begin{aligned}
P(\text{FN}_{\text{gate}}) &= P(\text{FP}_{\text{Bloom}}) \approx \left(1 - e^{-hn/m}\right)^h > 0, \\
P(\text{FN}_{\text{gate}}) &= P(\text{FP}_{\text{Cuckoo}}) \approx 1 - \left(1 - 2^{-f}\right)^{2b} \approx \frac{2b}{2^f} > 0
\end{aligned}
\tag{7}
$$

2. *Frequency Sketches (Count-Min Sketch <sup>[23]</sup>)*: A Count-Min sketch of width $w$ and depth $d_{\text{cms}}$ maps each class $t$ to $d_{\text{cms}}$ buckets via universal hash functions and returns the minimum bucket count $\hat{c}(t) = \min_{j} C[j, h_j(t)]$. Because hash collisions only add non-negative counts from other equivalence classes, Count-Min error is strictly **one-sided overestimation**: $\hat{c}_{\text{hist}}(t^*) \ge c_{\text{hist}}^W(t^*) = 0$, with $P(\hat{c}_{\text{hist}}(t^*) \ge k - 1) > 0$ whenever $w < |\text{supp}(D_W)|$. Overestimation is precisely the unsafe direction that violates Precondition PC-2.
3. *Cardinality Intersection Sketches (HLL++ <sup>[21]</sup> and Theta Sketches <sup>[22]</sup>)*: Native lakehouse metadata (such as Apache Iceberg Puffin files) stores sketches strictly per individual column for 1D distinct counts. Such 1D sketches cannot answer joint multi-attribute equivalence class queries without assuming attribute independence (MaxEnt) or computing copula lower bounds, both of which collapse (Theorems 1 & 2). Even if table metadata were hypothetically extended to maintain sketches over composite tuples $\pi_Q(r)$ or compute set intersections over record-ID sketches, variance and discretization destroy correctness. For inclusion-exclusion sketches (such as HyperLogLog++), estimating intersection size via $|A \cap B| = |A| + |B| - |A \cup B|$ propagates the estimation variance of the union sketch directly into the intersection estimate:

$$
\sigma(\widehat{|A \cap B|}) \approx \frac{1.04}{\sqrt{m}} \cdot |A \cup B| \tag{8}
$$

   For $|A| = 2,371,699$ rows and $m = 16,384$ registers ($p=14$), the standard deviation on the union estimate is $\sigma \approx \frac{1.04}{128} \times 2.37 \times 10^6 \approx 19,250\text{ records}$, completely swamping sub-$k$ thresholds. For sampled set-intersection sketches (such as Theta sketches) with native hash key sampling rate $\theta = m / |A \cup B|$, let $A$ denote the historical dataset row identifiers ($|A| = 2,371,699$) and let $B$ denote the candidate cohort matching predicate set (where $|A \cup B| \approx |A|$). Consider an under-threshold cohort $t^*$ with true historical multiplicity $1 \le c_{\text{hist}}^W(t^*) \le k - 2$ and batch multiplicity $c_{\text{adm}}(t^*) = 1$, so true post-commit count is $c_{\text{hist}}^W(t^*) + 1 < k$ (which must be quarantined). With $|A| = 2,371,699$ and $m = 16,384$ registers ($\theta \approx 6.91 \times 10^{-3} < 1/k$), whenever a sampled hash key of cohort $t^*$ survives into $S_A \cap S_B$ (with non-zero probability $\ge \theta > 0$), the Horvitz-Thompson estimator scales the single observed sample to:

$$
\widehat{|A \cap B|} = \frac{1}{\theta} = \frac{|A \cup B|}{m} = \frac{2,371,699}{16,384} \approx 144.8\text{ records} \gg k = 5
$$

   causing an immediate false admission ($P(\text{FN}_{\text{gate}}) \ge \theta > 0$). Across a micro-batch containing hundreds of sparse cohorts, the probability of at least one illegal admission approaches $1 - (1-\theta)^{|B_{\text{sparse}}|} \approx 1.0$ (Figure 2(a)). Sketches can be sound *only* when used in the fail-closed direction (e.g., Stage 1 proving $c_{\text{hist}}^W(t) = 0$ via empty bounding intervals or empty hash bins where zero collisions occur, guaranteeing $FN = 0$), but sketches cannot authorize admission when counts must be proven $\ge k$. $\blacksquare$

### 3.3 Theorem 2: Fréchet-Hoeffding Copula Lower-Bound Degeneracy

To eliminate false negatives ($FN = 0$) using 1D marginal histograms stored in database catalogs, one can invoke Sklar's Theorem <sup>[24]</sup> and the Fréchet-Hoeffding inequality <sup>[25, 43]</sup>, which bounds the joint probability of $d$ events $A_1, \dots, A_d$ from below by $\max\left(0, \sum_{i=1}^d P(A_i) - (d - 1)\right)$.

**Theorem 2 (Copula Lower-Bound Zero-Degeneracy).** *Let $Q = (q_1, \dots, q_d)$ be a quasi-identifier schema with $d \ge 2$, and let $P(A_i) = c_{\text{hist}}^W(q_i = t_i) / |D_W|$ denote the 1D marginal selectivity of coordinate $t_i$ along dimension $i$. Define the marginal deficit $\delta_i = 1 - P(A_i)$. The Fréchet-Hoeffding / Fréchet-Bonferroni lower bound on joint equivalence-class selectivity:*

$$
\mathcal{L}(t) = \max\left(0, \; \sum_{i=1}^d P(A_i) - (d - 1)\right) \tag{9}
$$

*degenerates identically to zero ($\mathcal{L}(t) \equiv 0$) if and only if $\sum_{i=1}^d \delta_i \ge 1$. In particular, if any two quasi-identifier dimensions satisfy $P(A_i) \le 0.5$, $\mathcal{L}(t) \equiv 0$ universally.*

*Proof.* Substituting $P(A_i) = 1 - \delta_i$ into the inner summation of Eq. (9) yields:

$$
\sum_{i=1}^d P(A_i) - (d - 1) = \sum_{i=1}^d (1 - \delta_i) - d + 1 = d - \sum_{i=1}^d \delta_i - d + 1 = 1 - \sum_{i=1}^d \delta_i \tag{10}
$$

Applying the $\max(0, \cdot)$ operator gives $\mathcal{L}(t) = \max\left(0, \; 1 - \sum_{i=1}^d \delta_i\right)$, which equals $0$ if and only if $\sum_{i=1}^d \delta_i \ge 1$. For any two dimensions $i, j$ with marginal selectivities $P(A_i) \le 0.5$ and $P(A_j) \le 0.5$, we have $\delta_i + \delta_j = (1 - P(A_i)) + (1 - P(A_j)) \ge 0.5 + 0.5 = 1.0$, forcing $\mathcal{L}(t) \equiv 0$ regardless of the remaining $d-2$ dimensions. *(Remark: While $W(u_1, \dots, u_d) = \max(0, \sum_{i=1}^d u_i - (d-1))$ satisfies the formal axioms of a copula strictly for $d = 2$—violating the $d$-increasing condition for $d \ge 3$—it remains a universally valid and sharp lower bound on joint event probabilities via the classical Fréchet-Bonferroni inequality).* $\blacksquare$

As shown in Figure 2(b), realistic quasi-identifiers have small marginal selectivities: a 3-digit ZIP prefix has $P(q_1) < 0.01$ ($\delta_1 > 0.99$), an age band has $P(q_2) < 0.15$ ($\delta_2 > 0.85$), and biological sex has $P(q_3) \approx 0.50$ ($\delta_3 \approx 0.50$), yielding $\sum \delta_i > 2.34 \gg 1$. Consequently, $\mathcal{L}(t) \equiv 0$ for both a dense cluster of 10,000 records and an empty void, resulting in 100% false rejections.

### 3.4 Theorems 3 & 4: Morton Space-Filling Curves, Negative-Space Soundness, and Dead-Space Inflation

To capture multi-dimensional locality in a single scalar index, normalized $d$-dimensional tuples can be projected onto a 1D Morton (Z-order) space-filling curve <sup>[26, 27]</sup>. Let $\phi_i: \mathcal{D}_i \to \{0, 1, \dots, 2^B - 1\}$ be an order-preserving $B$-bit quantization of dimension $i$. The Morton bit-interleaving operator $Z: \{0, \dots, 2^B - 1\}^d \to \{0, \dots, 2^{dB} - 1\}$ is defined as:

$$
Z(\mathbf{q}) = \sum_{j=0}^{B-1} \sum_{i=1}^d \text{bit}_j(\phi_i(q_i)) \cdot 2^{j \cdot d + (i - 1)}, \qquad \text{where } \text{bit}_j(v) = \left\lfloor \frac{v}{2^j} \right\rfloor \bmod 2 \tag{11}
$$

Because each output bit at position $j \cdot d + (i - 1)$ uniquely encodes the $j$-th bit of coordinate $i$, $Z$ is a bijection on the discretized grid $\Omega_B = \{0, \dots, 2^B - 1\}^d$. Given a lakehouse snapshot $D_W$ partitioned across $M$ Parquet files $\mathcal{F} = \{f_1, \dots, f_M\}$, each file $f \in \mathcal{F}$ spans a 1D Morton bounding interval $I_f = [Z_{\min}(f), Z_{\max}(f)]$, where $Z_{\min}(f) = \min_{r \in f} Z(g(r))$ and $Z_{\max}(f) = \max_{r \in f} Z(g(r)).$ Let $\Omega_{\text{occ}} = \bigcup_{f \in \mathcal{F}} I_f$ denote the union of all historical file intervals, and let its complement $\mathcal{V} = \{0, \dots, 2^{dB}-1\} \setminus \Omega_{\text{occ}}$ denote the **Spatial Void**.

**Theorem 3 (Soundness of Negative Morton Bounds).** *If an incoming equivalence class $t \in \Omega_B$ maps to a Morton coordinate $z = Z(t) \in \mathcal{V}$ (i.e., $z \notin \bigcup_{f \in \mathcal{F}} [Z_{\min}(f), Z_{\max}(f)]$), then its historical multiplicity in $D_W$ is deterministically zero: $c_{\text{hist}}^W(t) \equiv 0$.*

*Proof.* Assume for contradiction that $c_{\text{hist}}^W(t) > 0$. Then there exists at least one committed record $r' \in D_W$ such that $g(r') = t$. Because $D_W = \bigcup_{f \in \mathcal{F}} f$, record $r'$ resides in some committed file $f^* \in \mathcal{F}$. By definition of the file's bounding interval $I_{f^*}$:

$$
Z_{\min}(f^*) = \min_{r \in f^*} Z(g(r)) \le Z(g(r')) \le \max_{r \in f^*} Z(g(r)) = Z_{\max}(f^*) \tag{12}
$$

Because $Z$ is a deterministic function and $g(r') = t$, we have $Z(g(r')) = Z(t) = z$. Thus $z \in [Z_{\min}(f^*), Z_{\max}(f^*)] \subseteq \Omega_{\text{occ}}$, which directly contradicts $z \in \mathcal{V} = \Omega_B \setminus \Omega_{\text{occ}}$. Therefore, $c_{\text{hist}}^W(t) \equiv 0$. $\blacksquare$

**Lemma 1 (Coordinate-Wise Monotonicity of Morton Bit-Interleaving).** *Let $\mathbf{a}, \mathbf{b} \in \{0, \dots, 2^B - 1\}^d$. Under the product partial order, if $\mathbf{a} \preceq \mathbf{b}$ (i.e., $a_i \le b_i$ for all $1 \le i \le d$), then $Z(\mathbf{a}) \le Z(\mathbf{b})$.*

*Proof.* Let $j^* \in \{0, \dots, B-1\}$ and $i^* \in \{1, \dots, d\}$ denote the most significant bit index and dimension where $a_{i^*}$ and $b_{i^*}$ differ. Because $a_{i^*} < b_{i^*}$, we have $\text{bit}_{j^*}(a_{i^*}) = 0$ and $\text{bit}_{j^*}(b_{i^*}) = 1$. Because bit position $j \cdot d + (i - 1)$ in Morton encoding strictly respects bit significance, the most significant differing bit in $Z(\mathbf{a})$ and $Z(\mathbf{b})$ is $0$ in $Z(\mathbf{a})$ and $1$ in $Z(\mathbf{b})$, proving $Z(\mathbf{a}) \le Z(\mathbf{b})$. $\blacksquare$

*Corollary 1 (Metadata-Only File Bounding).* *For any Parquet file $f$ with per-column generalized lower and upper bounds $\mathbf{L}_f' = (g_1(L_{f,1}), \dots, g_d(L_{f,d}))$ and $\mathbf{U}_f' = (g_1(U_{f,1}), \dots, g_d(U_{f,d}))$, the extreme Morton corner codes bound every record $r \in f$ without row scanning: $Z(\mathbf{L}_f') \le \min_{r \in f} Z(g(r)) \le \max_{r \in f} Z(g(r)) \le Z(\mathbf{U}_f')$.*

Crucially, while Lemma 1 establishes coordinate-wise dominance monotonicity ($\mathbf{a} \preceq \mathbf{b} \implies Z(\mathbf{a}) \le Z(\mathbf{b})$), the mapping is **not** an order isomorphism: $Z(\mathbf{a}) \le Z(\mathbf{x}) \le Z(\mathbf{b})$ does **not** imply $\mathbf{a} \preceq \mathbf{x} \preceq \mathbf{b}$. While Theorem 3 proves that falling *outside* all 1D Morton intervals guarantees $c_{\text{hist}}^W(t) = 0$, falling *inside* an interval $[Z_{\min}(f), Z_{\max}(f)]$ does **not** imply that $c_{\text{hist}}^W(t) > 0$ when $d$ grows, due to fractal dead-space inflation and the non-convex geometry of space-filling curves:

**Theorem 4 (Morton Dead-Space Inflation and Exponential Density Decay).** *In a $d$-dimensional discretized space $\Omega_B = \{0, \dots, 2^B - 1\}^d$, let $f$ be a data file of $N$ records whose bounding box spans across the primary dyadic division of the domain (containing at least one tuple $\mathbf{x}^{(1)} = \mathbf{0}$ with $Z(\mathbf{x}^{(1)}) = 0$ and at least one tuple $\mathbf{x}^{(2)}$ with most significant bit set along dimension $m$, $Z(\mathbf{x}^{(2)}) \ge 2^{(B-1)d + (m-1)}$). The 1D Morton bounding interval span satisfies $|I_f| = Z_{\max}(f) - Z_{\min}(f) + 1 \ge 2^{(B-1)d} + 1$, and the density ratio $
ho$ of occupied points in $f$ to $|I_f|$ decays exponentially with dimension $d$:*

$$

ho = rac{|\{Z(g(r)) \mid r \in f\}|}{|I_f|} \le rac{N}{2^{(B-1)d} + 1} = \mathcal{O}\left(N \cdot 2^{-(B-1)d}
ight) 	ag{13}
$$

*Proof.* By Eq. (11), setting the most significant bit ($j = B-1$) of dimension $m \ge 1$ adds $2^{(B-1)d + (m-1)} \ge 2^{(B-1)d}$ to the Morton scalar code. Because $\mathbf{x}^{(2)}$ has its most significant bit set along dimension $m$, $Z_{\max}(f) \ge Z(\mathbf{x}^{(2)}) \ge 2^{(B-1)d}$. With $\mathbf{x}^{(1)} = \mathbf{0}$, $Z_{\min}(f) = 0$. Therefore, the bounding interval span satisfies:

$$
|I_f| = Z_{\max}(f) - Z_{\min}(f) + 1 \ge 2^{(B-1)d} - 0 + 1 = 2^{(B-1)d} + 1 	ag{14}
$$

Because $f$ contains at most $N$ distinct records, the occupied fraction of the scalar bounding interval is bounded by $
ho \le rac{N}{2^{(B-1)d} + 1} = \mathcal{O}\left(N \cdot 2^{-(B-1)d}
ight)$. $lacksquare$

**The Cartesian Spoof Vulnerability and Step 4 Box Refinement**: For $B = 16$ bits and $d = 7$ dimensions, $2^{(B-1)d} = 2^{105} pprox 4.05 	imes 10^{31}$. As depicted in Figure 2(c), the 1D interval $[Z_{\min}(f), Z_{\max}(f)]$ weaves across disconnected empty quadrants of $\Omega_B$. An adversary—or natural data drift—can construct a synthetic tuple $x^* = (q_{1,A}, q_{2,B}, \dots, q_{d,A})$ by combining marginal values that appear frequently in separate historical clusters $A$ and $B$ but have never co-occurred ($c_{\text{hist}}^W(x^*) = 0$). Because $Z(x^*)$ lies numerically between $Z(A)$ and $Z(B)$, a naive 1D interval test alone fails to reject $x^*$, yielding a **94.0% to 100.0% slip rate**.
*Aegis Resolution*: Aegis eliminates this vulnerability through **two-step refinement** ($\S 4.2$). The Morton interval $[Z(\mathbf{L}'), Z(\mathbf{U}')]$ is used strictly as a fast candidate file filter; candidate matches must then pass **Step 4 Exact Axis-Aligned Box Refinement**:
$$\mathbf{x} \in \prod_{i=1}^d [L_{f,i}', U_{f,i}'] \iff orall i \in \{1, \dots, d\}: L_{f,i}' \le g_i(
u_i(x_i)) \le U_{f,i}'$$
If $\mathbf{x}$ falls outside the bounding box for even a single coordinate, it is soundly eliminated. Points falling within overlapping file boxes are then authoritatively verified by Stage 2's exact prefix trie, completely eliminating Cartesian spoof slips ($0.0\%$ slip rate).

---

## 4. Dual-Stage Spatial-Trie Index Architecture

The theoretical findings of Section 3 dictate our core architectural principle: **spatial bounding structures can soundly prove historical absence ($c_{\text{hist}}^W(t) = 0$), whereas only an exact, collision-free index can authorize admission when $c_{\text{adm}}(t) < k$**. Aegis realizes this division of labor through a two-stage in-memory architecture implemented in Rust (`crates/aegis-core`) and illustrated in Figure 3.

![Figure 3: Aegis Dual-Stage Spatial-Trie Architecture and Normative Commit Protocol (Steps A - I)](figures/fig3_aegis_dual_stage_architecture.png)
*Figure 3: End-to-end Aegis architecture and normative commit protocol (Steps A through I), showing pre-evaluation scrubbing and generalization, the Stage 1 Subspace Morton Void Gate over NMI cliques, the authoritative Stage 2 Cardinality-Ordered Adaptive Prefix Trie, and the linearizable OCC storage commit and quarantine lifecycle. Vector source: [`fig3_aegis_dual_stage_architecture.svg`](figures/fig3_aegis_dual_stage_architecture.svg).*

### 4.1 Lemma 2: Subspace Projection Monotonicity and NMI Partitioning

To mitigate the exponential dead space of Theorem 4, Aegis partitions the orderable quasi-identifier attributes $Q_{	ext{ord}} \subseteq Q$ (numeric, temporal, and discrete ordered dimensions; categorical strings bypass Stage 1 and are indexed directly by Stage 2) into $m$ low-dimensional **subspace cliques** $\mathcal{C} = \{S_1, S_2, \dots, S_m\}$ such that $igcup_{j=1}^m S_j = Q_{	ext{ord}}$ and $1 \le |S_j| \le 3$. This decomposition is justified by the following monotonicity property:

**Lemma 2 (Subspace Projection Monotonicity).** *For any quasi-identifier set $Q$, any non-empty subset $S \subseteq Q$, and any equivalence class tuple $t \in \Omega_Q$, let $\pi_S(t)$ denote the coordinate projection of $t$ onto the attributes in $S$. At any storage watermark $W$, the historical multiplicity satisfies:*

$$
c_{	ext{hist}, Q}^W(t) \le c_{	ext{hist}, S}^W(\pi_S(t)) 	ag{15}
$$

*Consequently, if there exists any clique $S_j \in \mathcal{C}$ for which $c_{	ext{hist}, S_j}^W(\pi_{S_j}(t)) = 0$, then $c_{	ext{hist}, Q}^W(t) \equiv 0$ strictly.*

*Proof.* For a fixed table state $D_W$, let $M_Q(t) = \{r \in D_W \mid \pi_Q(g(r)) = t\}$ be the set of historical rows matching $t$ across all $d$ attributes, and let $M_{S_j}(t) = \{r \in D_W \mid \pi_{S_j}(g(r)) = \pi_{S_j}(t)\}$ be the set of rows matching $t$ on the subset $S_j \subseteq Q$. For every $r \in M_Q(t)$, equality on all coordinates $q \in Q$ implies equality on the subset $q \in S_j$, so $r \in M_{S_j}(t)$. Thus $M_Q(t) \subseteq M_{S_j}(t)$. Under both the `EVENT` model ($c(t) = |M(t)|$) and the `ENTITY` model ($c(t) = |\{e(r) \mid r \in M(t)\}|$), set inclusion preserves cardinality monotonicity: $c_{\text{hist}, Q}^W(t) \le c_{\text{hist}, S_j}^W(\pi_{S_j}(t))$. Because multiplicities are non-negative integers, $c_{\text{hist}, S_j}^W(\pi_{S_j}(t)) = 0 \implies c_{\text{hist}, Q}^W(t) = 0$. $\blacksquare$

**Crucial One-Sidedness Corollary**: Lemma 2 is intentionally asymmetric. A zero count on *any* clique $S_j$ proves $c_{\text{hist}, Q}^W(t) = 0$ (enabling immediate fast-path quarantine when $c_{\text{adm}}(t) < k$). Because Lemma 2 holds for any subset $S \subseteq Q$, observing a proven zero on any orderable projection ($c_{\text{hist}, S_j}^W(\pi_{S_j}(t)) = 0$ for $S_j \subseteq Q_{\text{ord}}$) strictly guarantees $c_{\text{hist}, Q}^W(t) \equiv 0$ for the full quasi-identifier tuple (including un-indexed categorical strings). If a schema contains solely categorical attributes without orderable dimensions, Stage 1 safely passes candidate cohorts to Stage 2 without false negatives. Conversely, observing $c_{\text{hist}, S_j}^W(\pi_{S_j}(t)) \ge k$ on every clique $S_j$ does **not** prove $c_{\text{hist}, Q}^W(t) \ge k$ (because of Cartesian spoofing across cliques). Therefore, Stage 1 is used exclusively to prove zeros; every class not short-circuited by Stage 1 must be verified by the full $d$-dimensional Stage 2 Prefix Trie.

**Automated Clique Construction via Normalized Mutual Information (NMI)**:
To maximize the fraction of novel tuples rejected by Stage 1, attributes placed in the same clique $S_j$ should exhibit strong statistical dependence so that their joint occupied bounding boxes enclose minimal empty space. During profiling (`python/aegis/profiler/cliques.py`), Aegis computes the pairwise Normalized Mutual Information matrix over a historical sample:

$$
\text{NMI}(q_u, q_v) = \frac{2 \cdot I(q_u; q_v)}{H(q_u) + H(q_v)}, \qquad I(q_u; q_v) = \sum_{x \in \mathcal{D}_u} \sum_{y \in \mathcal{D}_v} p(x, y) \log_2 \frac{p(x, y)}{p(x)p(y)} \tag{16}
$$

where $H(\cdot)$ denotes Shannon entropy and $\text{NMI} \in [0, 1]$. Aegis constructs a weighted dependency graph $G = (Q_{\text{ord}}, E, \text{NMI})$ and executes a deterministic greedy clique cover: it selects the highest-weight unassigned edge $(u, v)$, adds a third unassigned vertex $w^*$ maximizing $\min(\text{NMI}(u, w^*), \text{NMI}(v, w^*))$ if that minimum exceeds the correlation floor $\tau = 0.10$, and repeats until all orderable attributes in $Q_{\text{ord}}$ belong to a clique of size $\le 3$.

### 4.2 Stage 1: Monotone Generalized File Boxes and Filter-and-Refine Void Proving

In `crates/aegis-core/src/stage1.rs`, Stage 1 operates on numeric, temporal (Date/Timestamp), and discrete ordered quasi-identifiers where total ordering allows sound spatial interval bounding $[L, U]$ (with categorical strings handled directly by Stage 2's lexicographic dictionary encoding). It ingests the per-column `[min, max]` statistics that lakehouse and columnar storage engines natively record per Parquet file or row group (e.g., DuckDB `pragma_storage_info`, Delta Lake `_delta_log` `add.stats`, or Iceberg `DataFile` lower/upper bounds).

**Monotone Bound Transformation (`PC-7`)**:
For each file or row group $f \in \mathcal{F}$ and each dimension $i \in S_j$, Aegis applies the column's normalization $\nu_i$ and monotone generalization $g_i$ (Eq. 1) to the raw storage bounds to form the generalized interval $[L_{f,i}', U_{f,i}'] = [g_i(\nu_i(\min_{f,i})), g_i(\nu_i(\max_{f,i}))]$. By the monotonicity of $g_i$, every record $r \in f$ satisfies $g_i(\nu_i(r.q_i)) \in [L_{f,i}', U_{f,i}']$, ensuring strict over-coverage even on baseline tables loaded prior to write-through enforcement.

**Two-Step Filter-and-Refine Query (`AEG-SPA-008`)**:
Each file box $B_{f, S_j} = \prod_{i \in S_j} [L_{f,i}', U_{f,i}']$ is mapped to its 16-bit quantized Morton corner interval $[Z(\mathbf{L}_{f, S_j}'), Z(\mathbf{U}_{f, S_j}')]$ and stored in a 1D interval index with an augmented prefix-maximum array `max_end` (`starts`, `ends`, `unit_indices`, `max_end`). Because Morton encoding is monotone in each coordinate ($\mathbf{a} \le \mathbf{b}$ coordinate-wise implies $Z(\mathbf{a}) \le Z(\mathbf{b})$ <sup>[27]</sup>), any point $\mathbf{x} \in B_{f, S_j}$ necessarily satisfies $Z(\mathbf{L}_{f, S_j}') \le Z(\mathbf{x}) \le Z(\mathbf{U}_{f, S_j}')$. When evaluating a candidate class $t$:
1. *Morton Interval Filter*: For each clique $S_j$, Stage 1 computes $z_j = Z(\pi_{S_j}(t))$ and queries candidate file boxes via binary partition search on `starts` (`partition_point(|&s| s <= z)`), scanning backward and pruning branches where `max_end[i] < z_j`.
2. *Exact Cartesian Box Refinement*: For each candidate file box whose Morton interval covers $z_j$, Stage 1 tests exact coordinate containment: $\forall i \in S_j, L_{f,i}' \le t_i \le U_{f,i}'$. This refinement step eliminates Morton false positives where $z_j$ falls inside the 1D Morton span $[Z(\mathbf{L}'), Z(\mathbf{U}')]$ but outside the axis-aligned hyper-rectangle $B_{f, S_j}$. If zero file boxes contain $\pi_{S_j}(t)$ for *any* clique $S_j$, Stage 1 returns a proven zero ($c_{\text{hist}}^W(t) \equiv 0$).

**Empirical Impact of Physical File Layout (Clustered vs. Unclustered Writes)**:
The void-proving effectiveness of Stage 1 depends directly on the tightness of file bounding boxes. In our benchmarks (`test_clustered_writes_knockout_comparison`):
- *Unclustered / Time-Ordered Ingestion*: When incoming records arrive in arbitrary order, each row group spans wide coordinate intervals ($[\min, \max]$ spans almost the full domain). Consequently, bounding boxes overlap heavily, and Stage 1 void proofs drop to $0.0\%$. In this scenario, Stage 1 safely passes all candidate rows to Stage 2 without false rejections ($FN = 0$).
- *Clustered / Z-Ordered Ingestion (`OPTIMIZE ZORDER`)*: When data files are clustered or sorted along quasi-identifier dimensions (standard practice in modern Delta Lake and Iceberg deployments), row-group bounding boxes become tight and disjoint. In this regime, Stage 1 achieves a **$100.0\%$ knockout rate** on out-of-domain and void queries, completely bypassing Stage 2 with zero in-memory trie touches.

**Why Stage 1 Remains Essential alongside an In-Memory Stage 2 Trie**:
Even though Stage 2 resides in memory during normal operation, Stage 1 fulfills three indispensable systems roles:**Why Stage 1 Remains Essential alongside an In-Memory Stage 2 Trie**:
Even though Stage 2 resides in memory during normal operation, Stage 1 fulfills three indispensable systems roles:
1. *Fast-Path Negative Short-Circuit*: Out-of-domain numeric coordinates, extreme temporal values, and novel 2D/3D ordered combinations are rejected at the first clique without traversing $d$ levels of the prefix trie.
2. *Degraded-Mode Fail-Safe Operation*: During cold start, policy cut-over, or asynchronous index rebuilds when Stage 2 is unavailable, Stage 1 combined with the in-batch short-circuit ($c_{\text{adm}}(t) \ge k$) continues to admit self-sufficient cohorts and quarantine proven voids with zero historical file I/O.
3. *Online Index Consistency Cross-Check*: Because Stage 1 is derived directly from immutable storage metadata, if Stage 1 proves $c_{\text{hist}}^W(t) = 0$ while Stage 2 reports $\mathtt{trie\_count}(t) > 0$, Aegis immediately detects in-memory state corruption, diverts the batch to the encrypted spool, and triggers an automated index rebuild.

### 4.3 Stage 2: Cardinality-Ordered Adaptive Prefix Trie (`SpatialTrie`)

Stage 2 (`crates/aegis-core/src/trie.rs`) maintains the exact historical multiplicity $c_{\text{hist}}^W(t)$ for every active equivalence class $t \in D_W$. During systems design, we benchmarked an open-addressing packed-key hash map baseline (`AHashMap<ClassKey, u32>`, `crates/aegis-core/src/hashed_baseline.rs`) against the cardinality-ordered adaptive prefix trie (`SpatialTrie`) using Criterion micro-benchmarks (`crates/aegis-core/benches/stage2.rs`). Table 4 presents the algorithmic properties and empirical Criterion benchmark measurements.

**Table 4: Stage 2 Index Structure Comparison and Criterion Micro-Benchmark Results (`crates/aegis-core/benches/stage2.rs`)**

| Architectural & Empirical Property | Flat Packed-Key Hash Map (`AHashMap`) | Adaptive Prefix Trie (`SpatialTrie`) | Empirical Criterion Measurement & Systems Impact |
| :--- | :--- | :--- | :--- |
| **Point Lookup Latency ($c_{\text{hist}}^W(t)$)** | $O(1)$ expected (**$18.04\text{ ns}$**) | $O(d)$ traversals ($21.56\text{ ns}$) | Packed hash map is $1.19\times$ faster on isolated 64-bit lookups; Trie matches throughput within $3.5\text{ ns}$ while enabling prefix sharing. |
| **Batch Insertion Latency** | $O(1)$ amortized (**$50.84\text{ ns}$**) | $O(d)$ node updates ($237.79\text{ ns}$) | Hash map inserts faster; both easily exceed the $1\text{M rows/s}$ ingestion budget ($< 250\text{ ns}$). |
| **Subspace / Marginal Query** | $O(\vert U \vert)$ full table scan | $O(\vert V_{\text{sub}} \vert)$ subtree traversal | **Trie is orders of magnitude faster** for marginal queries and retraction erosion audits. |
| **Memory Footprint (NYC TLC 150k)** | $12.56\text{ MB}$ ($153.7\text{ B/class}$) | **$5.27\text{ MB}$** ($64.51\text{ B/class}$) | **Trie achieves $0.42\times$ memory footprint** (saving $58.0\%$ RAM) via prefix sharing over un-shared tuple hash models (ADR 0001). |
| **Memory Footprint (NYC TLC 2.96M)** | $71.48\text{ MB}$ ($128.0\text{ B/class}$) | **$18.64\text{ MB}$** ($35.01\text{ B/class}$) | **Trie achieves $0.26\times$ memory footprint** ($558,450$ classes in $1,182,962$ nodes, saving $74.0\%$ RAM) on real correlated mobility traces. |
| **Small-Degree Node Overhead** | Uniform hash bucket load-factor slack | Dual-node: `Node::Small` sorted vector $\to$ `Node::Large` (`HashMap`) | **Avoids hash table allocation** on $>85\%$ of nodes with branching degree $\le 32$ using cache-friendly binary search. |
| **Regulatory Record Retraction** | $O(\vert U \vert)$ full rehash/tombstones | $O(\vert V_{\text{sub}} \vert)$ direct subtree decrement | **Trie natively supports subtree erosion auditing** and pruning without global state re-allocation. |

**Ascending Cardinality Level Ordering**:
Let $\text{NDV}(q_i)$ denote the observed domain cardinality of quasi-identifier $q_i$. If high-cardinality attributes (e.g., `PULocationID` with 260 zones and `DOLocationID` with 261 zones in NYC TLC <sup>[40]</sup>) are placed at depths 1 and 2 of the trie, the upper two levels immediately fan out to $260 \times 261 = 67,860$ nodes. Instead, `SpatialTrie` sorts the quasi-identifier dimensions by ascending cardinality via a permutation $\pi$ such that:

$$
\text{NDV}(q_{\pi(1)}) \le \text{NDV}(q_{\pi(2)}) \le \dots \le \text{NDV}(q_{\pi(d)}) \tag{17}
$$

On NYC TLC, placing `payment_type` (5 values), `RatecodeID` (6 values), and `distance_tier` (6 tiers) at the top three levels bounds the depth-3 node count to at most $5 \times 6 \times 6 = 180$ nodes—a $377\times$ upper-tree reduction that decreases total trie node count by $40\%\text{--}55\%$.

**Degree-Adaptive Node Representation**:
Inspired by Adaptive Radix Trees (ART) <sup>[30]</sup>, internal nodes in `SpatialTrie` (`crates/aegis-core/src/trie.rs`) dynamically adapt their physical layout based on branching degree $\text{deg}(v)$:
- **`Node::Small` ($\text{deg}(v) \le 32$)**: Stores child edges in sorted parallel contiguous vectors `keys: Vec<u32>` and `children: Vec<u32>` queried via `keys.binary_search(&key)`. This provides cache-friendly $O(\log_2 \text{deg})$ traversal and eliminates hash bucket and collision-chain overhead for the vast majority of inner nodes.
- **`Node::Large` ($\text{deg}(v) > 32$)**: Dynamically promotes the node to a `hashbrown::HashMap<u32, u32>` upon inserting the 33rd distinct child coordinate (`LLR-TRIE-002`), ensuring $O(1)$ child lookup at wide lower levels.

**Deterministic Memory Capacity Model**:
The total memory footprint of Aegis is governed by the analytical capacity equation (`AEG-MEM-001`):

$$
M_{\text{total}} = M_{\text{trie}} + M_{\text{entity}} + M_{\text{dict}} + M_{\text{quarantine}} + M_{\text{stage1}} \tag{18}
$$

where $M_{\text{trie}} = \sum_{v \in V} \left(\text{sizeof}(\text{TrieNode}) + \text{deg}(v) \cdot \text{sizeof}(\text{Edge})\right)$, $M_{\text{entity}}$ accounts for the 128-bit pseudonymous entity hash sets under the `ENTITY` subject model, and $M_{\text{dict}}$ stores the bijective string-to-`u32` domain dictionaries (`PC-6`). On the 7-dimensional NYC TLC benchmark, `Trie` achieves an empirical footprint of **$64.51\text{ bytes per equivalence class}$** ($5.27\text{ MB}$ for 85,708 classes), compressing further to **$35.01\text{ bytes per class}$** ($18.64\text{ MB}$ for 558,450 classes) on the real-world 2.96M NYC TLC trace, well within our analytical $64\text{ B/class}$ capacity ceiling. On un-generalized synthetic stress archetypes where classes are $99.8\%\text{--}100\%$ unique singletons (e.g., `synthetic_uniform`), per-node pointer allocations yield $225\text{--}397\text{ B/class}$, establishing empirical upper bounds under extreme sparsity.

---

## 5. Transaction Protocol, Quarantine Lifecycle, and Adversarial Hardening

### 5.1 Normative Admission Pipeline and Fixpoint Recomputation

To ensure that Preconditions PC-1 through PC-7 are never violated by partial batch failures or row-level filters, Aegis executes a strict 9-step admission procedure (`python/aegis/gate.py`), formalized in Algorithm 1:

```
Algorithm 1: Normative Aegis Admission and Linearizable Commit Procedure (Steps A - I)
Input: Candidate Arrow RecordBatch B, Policy P (threshold k, mode M_tx), Storage Adapter S
Output: EvaluationResult (Admitted Batch A, Quarantined Batch Q_sub, Audit Entry H_i)

1.  [Step A: Batch & Scrub Verification]
    Verify schema_signature(B) == P.schema_sig and policy_hash(P).
    For each direct identifier col c in P.direct_identifiers:
        If P.form(c) in {RAW, UNKEYED_HASH} or regex_luhn_detect_pii(B[c]) -> ABORT_BATCH (write 0 rows).

2.  [Step B: Canonical Normalization & Anchor Validation]
    For each row r in B: canonicalize Unicode NFC, map -0.0 -> 0.0, validate anchor QIs.
    Route malformed rows to Q_invalid; let B_valid = B \ Q_invalid.

3.  [Step C & D: Monotone Write-Through Generalization]
    Transform each row r in B_valid to generalized representation r' = g(r) -> class key t (Write-Through PC-3).

4.  [Step D.2: Per-Source Burst Rate Filtering (AEG-ADV-004)]
    Filter excess rows exceeding per-source sliding-window arrival rate baselines (z-score limit) into Q_burst; let B_cand = B_gen \ Q_burst.

5.  [Step E: Candidate Aggregation & Deduplication]
    Group non-quarantined rows by class key t; compute candidate multiplicity c_batch(t)
    and extract entity tokens (deduplicating anchors under SUBJECT/ENTITY model, or row count under EVENT model).

6.  [Step F: Dual-Stage Zero-I/O Evaluation at Watermark W & Provenance Diversity]
    Read current trie watermark W = Stage2.watermark().
    For each unique class t in B_cand:
        If not satisfies_provenance(t, P.min_sources):
            verdict[t] = QUARANTINE                            // Sybil cohort stuffing defense (AEG-ADV-003)
        Else If c_batch(t) >= k:
            verdict[t] = ADMIT                                 // Step F.1: In-batch self-sufficient cohort
        Else If Stage1.proves_void(t, W):
            If Stage2.is_available() and Stage2.lookup(t, W) > 0:
                SpoolToEncryptedDisk(B); EnterDegradedMode()   // Index consistency cross-check failure
            verdict[t] = QUARANTINE                            // Step F.2: Proven historical void (c_hist == 0)
        Else If Stage2.is_available():
            c_hist = Stage2.lookup(t, W)
            c_adm = compute_entity_delta(entities, Stage2, t) if P.is_entity else c_batch(t)
            verdict[t] = (c_hist + c_adm >= k) ? ADMIT : QUARANTINE  // Step F.3: Authoritative Trie
        Else:
            SpoolToEncryptedDisk(B); RETURN SPOOLED            // Degraded mode fail-closed fallback

7.  [Step G: Transaction Mode Resolution]
    If M_tx == ALL_OR_NOTHING and exists t with verdict[t] == QUARANTINE:
        Mark all rows in B as QUARANTINE.
    Else:
        Split B into admitted batch A and quarantined batch Q_sub (ROW_LEVEL_SPLIT).
    If any post-aggregation row removal occurred, recompute Steps E-F until admitted set A reaches a fixpoint.

8.  [Step H: Linearizable Storage Commit under Optimistic Concurrency Control]
    Acquire commit lock; verify S.current_watermark() == W.
    While S.current_watermark() != W and retries < 4:
        Hydrate Stage1 and Stage2 with S.read_changeset(from=W, to=S.current_watermark()).
        Update W = S.current_watermark(); re-execute Steps F-G over B_cand; retries += 1.
    If S.current_watermark() != W -> SpoolToEncryptedDisk(B); RETURN SPOOLED. // OCC retry ceiling
    Write admitted partition A to protected table D_(W+1) and sub-k partition Q_sub to Quarantine Store.
    If storage write fails -> SpoolToEncryptedDisk(B); RETURN SPOOLED.

9.  [Step I: Post-Commit State Application & Cryptographic Audit Logging]
    Stage2.apply_increments(A, new_watermark=W+1)              // Increment-After-Commit (Invariant I2)
    Stage1.refresh_bounds(W+1); Snapshotter.notify(len(A))
    H_i = AuditLedger.append_entry(W+1, P.hash, counts(A, Q_sub)) // SHA-256 chained + Ed25519 signed
    EnforceConstantTimeFloor(start_time, P.min_response_ms)    // Enforced at REST proxy boundary (AEG-ADV-006)
    RETURN (A, Q_sub, H_i)
```

Note two subtle correctness properties in Algorithm 1:
- **Small-Batch Direct Run Scanning ($|B| \le 256$)**: When evaluating interactive or streaming micro-batches with $|B| \le 256$ rows (`small_batch_max_rows: 256`), allocating an intermediate hash aggregation table incurs unnecessary heap overhead. In `crates/aegis-core/src/gate.rs`, batches with $|B| \le 256$ execute direct vector-sorted run scanning against `SpatialTrie`, achieving a median single-row latency of $44\ \mu\text{s}$ ($\S 7.5$). For large batches ($|B| > 256$), candidate rows are aggregated into a `hashbrown::HashMap<ClassKey, ...>` before deterministic sorted evaluation.
- **Step G Fixpoint Invariant**: Because `c_adm(t)` in Invariant I1 (Eq. 4) is defined over the *final admitted set* $A \subseteq B$, any step that removes rows from a candidate batch after initial grouping must trigger fixpoint re-evaluation of the affected classes so that a cohort reduced below $k - c_{\text{hist}}^W(t)$ is never partially admitted. Because candidate transitions are strictly monotonically non-increasing ($A_{i+1} \subseteq A_i$) over finite candidate batch $B$, the fixpoint loop is guaranteed to terminate in at most $|B|$ iterations (in practice, terminating in $\le 2$ passes).

### 5.2 Vulnerabilities of In-Memory Coalescing Windows in Streaming Privacy

In streaming ingestion, the $k$ records belonging to a small equivalence class frequently arrive across separate micro-batches separated by tens or hundreds of milliseconds. Prior streaming anonymization frameworks (such as CASTLE <sup>[31]</sup> and delay-constrained sliding windows <sup>[33]</sup>) hold arriving tuples in a volatile **in-memory coalescing window** (e.g., $\Delta \tau = 200\text{ ms}$) before making an admission or generalization decision.

During systems design, we formally analyzed and rejected in-memory coalescing windows due to three severe systems and security vulnerabilities (Figure 4):
1. **Window Crash Data Loss**: If the ingestion proxy acknowledges (or buffers) streaming records in volatile heap memory for $200\text{ ms}$ and experiences an OOM kill, container eviction, or power fault prior to window expiration, in-flight records are permanently lost.
2. **Unbounded Micro-Burst Heap Exhaustion**: Under sudden traffic spikes, holding all arriving sub-$k$ cohorts in RAM across a temporal window causes heap allocation to scale with ingestion velocity rather than distinct equivalence classes, violating `AEG-MEM-001`.
3. **ACK-Latency Timing Side-Channel (`AEG-ADV-006`)**: If records belonging to already-populated historical classes ($c_{\text{hist}}^W(t) \ge k$) are committed and acknowledged immediately ($\approx 1.6\text{ ms}$), whereas records belonging to novel or sub-$k$ classes ($c_{\text{hist}}^W(t) < k$) are buffered for up to $200\text{ ms}$ awaiting sibling arrivals, an external `ADV-3` observer submitting a single probe record can immediately deduce whether $t$ exists in the historical table by measuring HTTP response latency.

![Figure 4: Architectural Analysis of Streaming Cohort Coalescing vs. Durable Quarantine Spooling](figures/fig4_coalescing_vs_durable_quarantine.png)
*Figure 4: Architectural comparison between (a) the rejected volatile in-memory coalescing window ($\Delta \tau = 200\text{ ms}$) and (b) Aegis's instant synchronous evaluation with AES-256-GCM durable quarantine spooling and constant-time response padding. Vector source: [`fig4_coalescing_vs_durable_quarantine.svg`](figures/fig4_coalescing_vs_durable_quarantine.svg).*

**The Aegis Solution (Instant Synchronous Gate + Durable Quarantine Reconciliation)**:
As shown in Figure 4(b), Aegis evaluates every arriving batch synchronously in $< 2\text{ ms}$ without temporal buffering:
- Cohorts satisfying $c_{\text{hist}}^W(t) + c_{\text{adm}}(t) \ge k$ are committed immediately to the protected table $D_{W+1}$.
- Sub-$k$ cohorts are written atomically to a durable, access-restricted **Quarantine Store** (`AUGMENTED`, `SEPARATE_SCHEMA`, or `JSON_BLOB` layout), or to an **AES-256-GCM encrypted emergency spool** (`.aegisspool`) if storage is unreachable.
- A background **Quarantine Reconciler Daemon** (`python/aegis/reconciler.py`) continuously monitors quarantined class multiplicities against advancing table watermarks. The moment cumulative arrivals in quarantine plus historical counts satisfy $c_{\text{hist}}^W(t) + c_{\text{quar}}(t) \ge k$, the reconciler promotes the cohort into the protected table via an **idempotent two-step state transition** via deterministic content-addressed batch IDs (`release-<sha256>`) and atomic status progression (`QUARANTINED` $\to$ `RELEASED`). If the reconciler crashes mid-promotion, recovery inspects the watermark ledger to prevent duplicate row insertion.

### 5.3 Watermark Optimistic Concurrency Control and Asymmetric Crash Safety

When multiple ingestion workers or reconciler threads commit concurrently, a naive check-then-act protocol suffers from the **Phantom Compliance Hazard**: two concurrent transactions $T_1$ and $T_2$ might both read watermark $W$, observe $c_{\text{hist}}^W(t) = k-1$, and independently conclude that their state transition is safe, or interleave with a concurrent retraction $\Delta D^-$.

**Concurrency Control, Mutex Serialization, and Atomic CAS**:
To guarantee linearizability without race conditions, Aegis enforces two synchronization layers:
1. *In-Process Commit Lock (`_commit_lock`)*: Within an Aegis instance, Step H (storage commit) and Step I (trie increment) are executed within a mutual exclusion critical section (`with self._commit_lock`). This prevents concurrent writer threads from interleaving watermark advancements with trie mutations.
2. *Storage Atomic Compare-and-Swap (CAS)*: Storage commits in Delta Lake and Apache Iceberg are executed as conditional atomic CAS operations against the table metadata version. If a concurrent external writer commits first, the storage engine rejects the commit with a version conflict. Aegis catches this conflict, fetches the change delta $\Delta D_{W 	o W'}$ from the table change data feed, hydrates Stage 1 and Stage 2 under the lock, and re-evaluates the candidate batch (up to 4 retries before spooling).
3. *Multi-Instance Coordination*: In distributed architectures, table partitions are routed to sticky Aegis gate instances (e.g., via Kafka partition keying or Iceberg REST proxy routing). If multiple instances coordinate over shared storage, state hydration from the change data feed is monotonic: each instance applies increments only for committed transactions strictly greater than its current local watermark, guaranteeing idempotency.

**Theorem 5 (Preservation of Invariant I2 Across Arbitrary Process Crashes).** *Under the asymmetric state mutation rule—Increment-After-Commit for admissions and Decrement-Before-Commit for retractions—the in-memory Stage 2 multiplicity $\mathtt{trie\_count}(t)$ satisfies $\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$ across all crash states.*

*Proof.* Let $\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$ hold prior to an operation at watermark $W$:
1. *Admission (Append $\Delta D^+$)*: In Algorithm 1, durable storage commit to $D_{W+1}$ (Step H) strictly precedes `Stage2.apply_increments` (Step I). If a crash occurs *before* Step H completes, $c_{\text{hist}}^W(t)$ is unchanged and $\mathtt{trie\_count}(t)$ is unchanged. If a crash occurs *after* Step H commits to durable storage but *before* Step I updates RAM (or before the next `.aegissnap` snapshot is persisted), the durable storage count increases to $c_{\text{hist}}^{W+1}(t) = c_{\text{hist}}^W(t) + c_{\text{adm}}(t)$, while the recovered snapshot retains the pre-commit count:

$$
\mathtt{trie\_count}_{\text{recovered}}(t) \le c_{\text{hist}}^W(t) \le c_{\text{hist}}^W(t) + c_{\text{adm}}(t) = c_{\text{hist}}^{W+1}(t) \tag{19}
$$

2. *Retraction (Erasure $\Delta D^-$)*: For any deletion batch removing records from class $t$ (`python/aegis/erosion.py`), Aegis enforces **Decrement-First** (`AEG-DEL-001`): `Stage2` decrements the class count—under the `EVENT` model, subtracting row erasures $\mathtt{trie\_count}(t) \leftarrow \max(0, \mathtt{trie\_count}(t) - c_{\text{del}}(t))$; under the `ENTITY` model, tracking per-entity encounter deletions via `EntityBookkeeper` and decrementing $\mathtt{trie\_count}(t)$ by 1 if and only if an entity's remaining encounters in class $t$ drop to zero—and synchronously flushes the snapshot (`.aegissnap`) to disk *before* the deletion is executed on durable storage $D_{W+1}$ (`python/aegis/gate.py`). If a crash occurs after the trie decrement but before the storage deletion completes, durable storage still holds $c_{\text{hist}}^W(t)$ while the trie holds $\mathtt{trie\_count}(t) < c_{\text{hist}}^W(t)$. Once storage deletion completes, $c_{\text{hist}}^{W+1}(t) \ge \mathtt{trie\_count}(t)$. If storage deletion fails permanently, Aegis attempts an in-memory `undo_retract()`; even if interrupted mid-rollback, the resulting underestimation preserves Invariant I2. In the rare event of a process crash prior to storage commit, both snapshot and storage report watermark $W$, safely retaining the conservative lower bound (fail-closed against illegal admissions) until the next scheduled watermark advance or `aegis verify --repair` restores bit-for-bit parity.

In every possible crash interleaving, $\mathtt{trie\_count}(t)$ errs exclusively on the side of *underestimation*, which is the mathematically safe fail-closed direction (Precondition PC-2). $\blacksquare$

### 5.4 Cryptographic Audit Ledger and Active Adversary Defenses

To defend against `ADV-2` (Sybil cohort stuffing), `ADV-3` (timing and verdict probing), and `ADV-4` (storage insider tampering), Aegis integrates four cryptographic and rate-limiting subsystems:
1. **Cryptographic Audit Ledger with SHA-256 Hash Chaining, Ed25519 Signatures, and HMAC Class Pseudonymization (`AEG-AUD-001..005`, `AEG-PII-007`)**: Every admission, quarantine, spool, and erosion event appends an immutable record to `python/aegis/ledger/ledger.py`, chained using SHA-256 and digitally signed with an Ed25519 private key:

$$
H_i = \text{SHA256}\left(H_{i-1} \parallel W_i \parallel \text{SHA256}(P) \parallel \text{verdict}_i \parallel \tau_i\right), \quad \sigma_i = \text{Sign}_{\text{Ed25519}}(K_{\text{sign}}, H_i) \tag{20}
$$

   while quasi-identifier equivalence class tokens stored in quarantine logs are pseudonymized using HMAC-SHA256 with `AEGIS_AUDIT_KEY` (`AEG-PII-007`) to prevent raw attribute disclosure. Any modification, deletion, or reordering of historical audit entries invalidates the hash chain or cryptographic signature and is caught by `aegis ledger verify`.
2. **AES-256-GCM Authenticated Encryption at Rest**: All persisted trie snapshots (`.aegissnap`) and emergency fault spools (`.aegisspool`) are encrypted using AES-256-GCM with unique 96-bit nonces and 128-bit authentication tags (`python/aegis/snapshotter.py` and `crates/aegis-core/src/engine.rs`).
3. **Provenance Diversity and Per-Source Burst Controls (`AEG-ADV-003..005`)**: When provenance defense is enabled, an equivalence class $t$ cannot be admitted or promoted from quarantine unless its records originate from at least $M_{\text{prov}}$ distinct authenticated source identities, neutralizing single-provider Sybil stuffing. Simultaneously, a 60-second sliding-window per-source arrival detector flags statistical burst anomalies exceeding $z$-score thresholds (`AEG-ADV-004`, `crates/aegis-core/src/gate.rs`), and the background reconciler re-runs the full gate decision procedure prior to releasing any quarantined cohort (`AEG-ADV-005`).
4. **Constant-Time Response Floor (`AEG-ADV-006`)**: To prevent timing side-channels between fast-path Stage 1 rejections ($\approx 45\ \mu\text{s}$) and Stage 2 evaluations ($\approx 1.6\text{ ms}$), the gate pads execution duration to a configurable response floor $\tau_{\text{floor}}$, ensuring indistinguishable response-time distributions across verdicts.

---

## 6. Multi-Engine Systems Architecture and Integration Modes

Aegis is engineered as a modular Rust workspace (`crates/aegis-core`, `crates/aegis-py`, `crates/aegis-c`) paired with a pluggable storage adapter contract (`python/aegis/adapters/base.py`). Table 5 summarizes the supported storage engines and integration modes.

**Table 5: Aegis Multi-Engine Storage Adapter and Integration Matrix**

| Storage Engine / Mode | Primary Module | ACID / OCC | Change Data Feed | Native Stage 1 Bounds | Partition Pruning | Supported Quarantine Layouts |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **DuckDB** (Embedded) | `adapters/duckdb.py` | Yes | Yes (Watermark table) | Yes (`pragma_storage_info`) | Yes | `AUGMENTED`, `SEPARATE_SCHEMA` |
| **Delta Lake** (S3/Local) | `adapters/delta.py` | Yes (`_delta_log`) | Yes (Delta CDF) | Yes (`add.stats` JSON) | Yes (Hive) | `AUGMENTED`, `SEPARATE_SCHEMA` |
| **Iceberg REST Proxy** | `proxy/server.py` | Yes (Catalog CAS) | Yes (Snapshot diff) | Yes (Manifest bounds) | Yes | Reject & Unlink (`AEG-ADP-022`) |
| **Oracle Database** | `adapters/oracle.py` | Yes (SCN) | Mode M5 Polling | No (Stage 2 exact) | No | `AUGMENTED` |
| **Mode M4 Native C ABI** | `crates/aegis-c` | Caller-managed | Caller-managed | Yes (RecordBatch / Bounds) | N/A | Caller-managed (`aegis_evaluate_json`) |
| **In-Memory Engine** | `adapters/memory.py` | Yes | Yes | No | No | `AUGMENTED`, `JSON_BLOB` |

### 6.1 Apache Iceberg REST Catalog Interceptor and OCC Retry Neutralization

In disaggregated Apache Iceberg deployments <sup>[12]</sup>, distributed compute engines (Apache Spark, Trino, Flink) first write staged Parquet data files to object storage and then issue an atomic `POST /v1/{prefix}/namespaces/{ns}/tables/{table}` (`CommitTableRequest`) to the Iceberg REST Catalog. Aegis's catalog proxy (`python/aegis/proxy/server.py`) intercepts this request inline, extracts the staged Parquet file URIs from the candidate `AddSnapshotUpdate`, projects the declared quasi-identifier columns into Arrow `RecordBatch` buffers, and evaluates them against `AegisGate`.

**The OCC Infinite Retry Hazard (`AEG-ADP-021` & `AEG-ADP-022`)**:
Standard Iceberg REST Catalogs return `HTTP 409 Conflict` (`CommitFailedException`) when a concurrent writer causes an optimistic concurrency conflict. However, Spark and Iceberg clients are programmed to treat `HTTP 409` as a transient version collision: the client automatically refreshes table metadata and **retries the exact same commit in a tight loop**. If a privacy gate returned `HTTP 409` on a $k$-anonymity violation, the compute engine would endlessly re-submit the violating batch, exhausting cluster resources.

To neutralize this hazard, the Aegis Iceberg proxy enforces two strict protocol rules:
1. **Deterministic Client Abort (`HTTP 400 Bad Request`)**: Whenever a commit violates Invariant I1, the proxy returns `HTTP 400 Bad Request` with a structured JSON payload (`error.type = "PrivacyPolicyViolationException"`). Iceberg clients classify `HTTP 400` as a non-retryable semantic error and immediately abort the transaction.
2. **Synchronous Pre-Response Unlinking (`AEG-ADP-022`)**: Because the compute engine wrote staged Parquet files to storage *before* calling `CommitTableRequest`, simply rejecting the metadata commit would leave unreferenced, non-compliant Parquet files lingering in storage until garbage collection runs. The Aegis proxy unlinks and deletes all rejected candidate Parquet files *synchronously before flushing the `HTTP 400` response bytes over the TCP socket*, eliminating any race window for unauthorized storage reads.

### 6.2 Mode M4 Native C ABI (`libaegis.so`) and Mode M5 Shadow Monitoring

For enterprise relational databases (such as Oracle Database or PostgreSQL) where external callouts must execute in unmanaged C/C++ address spaces without Python interpreter overhead, `crates/aegis-c/src/lib.rs` exposes a stable C ABI (`include/aegis.h`, compiled to `libaegis.so` and `libaegis.a`). Callers instantiate an engine via `aegis_open(snapshot_path, policy_json, err_buf, err_len)` and evaluate candidate micro-batches formatted as JSON row arrays via `aegis_evaluate_json(engine, records_json, batch_id, &out_verdict, &out_admitted, &out_quarantined, err_buf, err_len)` with deterministic status codes (`0` for success, `-1` on error).

For primary operational OLTP systems of record (such as a hospital's live clinical EHR table) where blocking or quarantining a write could interfere with patient care, Aegis provides **Mode M5 Operational Shadow Monitoring** (`aegis monitor`, `python/aegis/monitor.py`). In Mode M5, Aegis polls newly committed rows asynchronously via `read_new_rows(since_watermark)` without intercepting or modifying the operational table, producing structured `MonitoringReport` diagnostics that quantify singleton exposure rates prior to downstream ETL extraction.

---

## 7. Experimental Methodology and Empirical Evaluation

We structure our empirical evaluation to answer seven specific Research Questions (**RQ1–RQ7**) testing both our theoretical impossibility proofs ($\S 3$) and systems performance guarantees ($\S 4\text{--}\S 6$).

### 7.1 Experimental Setup, Hardware Environments, and Benchmark Corpuses

To isolate algorithmic performance from cloud hypervisor scheduling interference, all benchmarks were executed across two distinct hardware environments:
1. **Virtualized Cloud Development Host (Baseline)**: 2 vCPUs (`AMD EPYC 7B12 @ 2.25 GHz`), $3.83\text{ GiB}$ DDR4 RAM, container volume storage, Debian Linux (kernel 6.1.0-53-cloud-amd64) x86_64 on GCP, representative of containerized edge and development environments.
2. **Dedicated Datacenter Server Host (`16-vcpu-gcp-vm`)**: 16 dedicated vCPUs (8 physical Zen 3 cores with 2 SMT threads each, `AMD EPYC 7B13` architecture), $62.8\text{ GiB}$ DDR4 RAM ($31.35\text{ GiB}$ profile during protocol sweeps), $100\text{ GB}$ persistent SSD (`ext4`), Debian GNU/Linux 12 (kernel 6.1.0-49), Rust 1.99 (`--release`, `-C opt-level=3`), Python 3.11.2, PyArrow 26.0.0, DuckDB 1.5.6.

To evaluate both real-world correlation structures and algorithmic worst-case bounds, our evaluation spans two complementary suites:
- **Real-World Empirical Lakehouse Traces**: Real-world mobility records from NYC TLC Yellow Taxi <sup>[40, 41]</sup> ($N = 2,964,624$ rows, $d = 7$, with $558,450$ distinct equivalence classes across $1,182,962$ trie nodes), clinical inpatient encounters from the Texas Department of State Health Services Public Use Data File <sup>[47]</sup> ($N = 100,000, d = 6..8$) and UCI Diabetes 130-US Hospitals <sup>[39]</sup> ($N = 101,766$ encounters, $d = 6$ quasi-identifiers across 4 cliques with Sweeney/HIPAA DGH generalization), demographic records from UCI Adult Census <sup>[38]</sup> ($N = 32,561, d = 9$), and financial transactions from PaySim <sup>[42]</sup> ($N = 25,000, d = 5..7$).
  *Baseline Ground-Truth Preparation*: Raw clinical and demographic datasets naturally contain high fractions of unique singletons. To establish a compliant baseline state $D_W$ satisfying $k=5$, baseline tables were prepared via standard domain generalization hierarchies (DGH <sup>[2, 3]</sup>)—such as interval binning of age into 5-year bands and truncation of ICD-9 codes to 3-digit chapters—raising non-singleton density from $0.5\%$ to $76.7\%$ (Defect D3).
- **Controlled Rust Engine Stress Archetypes (`benchmarks/run_protocol.py`)**: Generated via the Rust benchmark harness, these schema-matched workloads (`nyc_taxi` $N=150,000$, `uci_diabetes` $N=101,766$, `uci_adult` $N=32,561$, `synthetic_uniform` $N=100,000$, and `synthetic_zipf` $N=100,000, s=1.25$) intentionally disable generalization and cross-attribute correlation, generating $94.8\%\text{--}100\%$ unique singletons ($M_{\text{exact}} \approx N$). By forcing all rows to bypass Stage 1 void short-circuiting and traverse the full depth-$d$ Stage 2 prefix trie, this suite stress-tests worst-case Stage 2 fanout, micro-batch latency, and concurrent CAS throughput under maximum pointer overhead.

---

### 7.2 RQ1: Empirical Validation of Metadata-Only Failure Modes (Verifying Theorems 1, 2, and 4)

We first evaluate whether native metadata approximations can enforce $k = 5$ across the Demographic (`uci_adult`), Healthcare (Texas Inpatient), and Financial (`PaySim`) benchmarks when subjected to 50 compliant cluster appends and 50 injected singleton/Cartesian spoof attacks per dataset.

**Table 6: Comparative Accuracy of Metadata-Only Baselines vs. Dual-Stage Spatial-Trie ($k = 5$)**

| Gating Mechanism | Adult Census ($d=6..10$) | Clinical Inpatient ($d=6..8$) | Financial PaySim ($d=5..7$) | Historical Disk I/O | Primary Empirical Verdict |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **1D Cartesian MaxEnt** | $FP = 100.0\%$ | $FP = 100.0\%$ | $FP = 100.0\%$ | $0\text{ B}$ | **Failed**: $2,697\times$ state overestimation rejects all safe batches |
| **Fréchet-Hoeffding Copula** | $FP = 100.0\%$ ($\mathcal{L}=0$) | $FP = 100.0\%$ ($\mathcal{L}=0$) | $FP = 100.0\%$ ($\mathcal{L}=0$) | $0\text{ B}$ | **Failed**: Bound collapses to $\mathcal{L} \equiv 0.0$ (Theorem 2) |
| **Puffin Theta / HLL++ Sketch** | $FN > 0\%$ ($\sigma \approx 12$) | $FN > 0\%$ | $FN > 0\%$ | $0\text{ B}$ | **Unsafe**: Register noise admits singletons (Theorem 1) |
| **Subspace Z-Bounds Only** | **$FN = 94.0\%$** ($47/50$ slips) | **$FN = 100.0\%$** ($50/50$ slips) | **$FN = 100.0\%$** ($50/50$ slips) | $0\text{ B}$ | **Unsafe**: Vulnerable to Cartesian spoofing (Theorem 4) |
| **Aegis Dual-Stage Spatial-Trie** | **$FN = 0.0\%, FP = 0.0\%$** | **$FN = 0.0\%, FP = 0.0\%$** | **$FN = 0.0\%, FP = 0.0\%$** | **$0\text{ B}$** | **Exact**: $50/50$ spoofs blocked; $100\%$ ground-truth parity |

As shown in Table 6, the empirical results confirm our theoretical predictions:
1. Cartesian 1D MaxEnt and Fréchet-Hoeffding copula bounds reject $100.0\%$ of compliant appends because they fail to capture cross-column correlation (Section 3.1) or collapse to zero when $\sum \delta_i \ge 1$ (Theorem 2).
2. Relying on subspace Z-order bounding boxes *without* Stage 2 verification allows $47/50$ ($94.0\%$) of Cartesian spoofs on Adult Census and $50/50$ ($100.0\%$) on Clinical and Financial datasets to slip through the gate, because the spoofed records combine valid marginal values that fall inside historical 1D Morton intervals (Theorem 4).
3. Coupling the Stage 1 Subspace Morton Void Gate with the Stage 2 Prefix Trie eliminates $100\%$ of false negatives ($FN = 0.0\%$) and false positives ($FP = 0.0\%$) with zero bytes read from historical Parquet files.

---

### 7.3 RQ2: Cross-Dataset Index Construction, Throughput, and Full-Scan Speedup

Table 7 reports the end-to-end performance of Aegis across the five standard benchmark datasets on both the 2-vCPU cloud development host and the 16-vCPU AMD EPYC 7B13 server, alongside our multi-million-row comparison against Apache Arrow/Parquet Full Table Scans (FTS).

**Table 7: Cross-Dataset Index Build Time, Single/Multi-Thread Throughput, and Batch Latency ($k = 5$, Batch Size $N = 1,000$)**

| Dataset Corpus | Dim ($d$) | Rows Evaluated | Metric | 2-vCPU Shared Host | 16-vCPU Dedicated Server | Server Speedup / Compliance |
| :--- | :---: | :---: | :--- | :---: | :---: | :---: |
| **`nyc_taxi`** | $7$ | $150,000$ | **Baseline Build Time** | $0.229\text{ s}$ | **$0.104\text{ s}$** | **$2.20\times$** ($28.8\times$ under $3.0\text{ s}$ spec) |
| | | | **Throughput (1 Thread)** | $190,381\text{ rows/s}$ | **$613,723\text{ rows/s}$** | **$3.22\times$** |
| | | | **Throughput (16 Threads)** | N/A (2 cores) | **$5,777,581\text{ rows/s}$** | **$5.78\times$ over $1\text{M/s}$ spec target** |
| | | | **Batch Latency p50 / p99** | $3.55\text{ ms} / 130.4\text{ ms}$ ($127.9\text{ ms}^*$) | **$1.63\text{ ms} / 1.65\text{ ms}$** | **$78.8\times$ p99 tail reduction** |
| **`uci_diabetes`** | $6$ | $101,766$ | **Baseline Build Time** | $0.063\text{ s}$ | **$0.064\text{ s}$** | $\approx 1.0\times$ (I/O bound) |
| | | | **Throughput (1 Thread)** | $121,259\text{ rows/s}$ | **$625,807\text{ rows/s}$** | **$5.16\times$** |
| | | | **Batch Latency p50 / p99** | $3.10\text{ ms} / 129.80\text{ ms}$ | **$1.60\text{ ms} / 1.63\text{ ms}$** | **$79.6\times$ p99 tail reduction** |
| **`synthetic_uniform`** | $7$ | $100,000$ | **Baseline Build Time** | $0.106\text{ s}$ | **$0.081\text{ s}$** | **$1.31\times$** |
| | | | **Throughput (1 Thread)** | $298,549\text{ rows/s}$ | **$607,811\text{ rows/s}$** | **$2.04\times$** |
| | | | **Batch Latency p50 / p99** | $3.34\text{ ms} / 3.98\text{ ms}$ | **$1.64\text{ ms} / 1.68\text{ ms}$** | **$2.37\times$ p99 tail reduction** |
| **`synthetic_zipf`** | $7$ | $100,000$ | **Baseline Build Time** | $0.112\text{ s}$ | **$0.090\text{ s}$** | **$1.24\times$** |
| | | | **Throughput (1 Thread)** | $301,304\text{ rows/s}$ | **$578,606\text{ rows/s}$** | **$1.92\times$** |
| | | | **Throughput (16 Threads)** | N/A (2 cores) | **$5,356,680\text{ rows/s}$** | **$5.36\times$ over $1\text{M/s}$ spec target** |
| | | | **Batch Latency p50 / p99** | $3.20\text{ ms} / 5.83\text{ ms}$ | **$1.71\text{ ms} / 2.34\text{ ms}$** | **$2.49\times$ p99 tail reduction** |
| **`uci_adult`** | $9$ | $32,561$ | **Baseline Build Time** | $0.117\text{ s}$ | **$0.117\text{ s}$** | $1.00\times$ |
| | | | **Throughput (1 Thread)** | $133,904\text{ rows/s}$ | **$198,607\text{ rows/s}$** | **$1.48\times$** |
| | | | **Batch Latency p50 / p99** | $7.34\text{ ms} / 8.90\text{ ms}$ | **$5.03\text{ ms} / 5.22\text{ ms}$** | **$1.71\times$ p99 tail reduction** |

*\* Across full cross-specification sweeps on the 2-vCPU development host (`benchmark-comparison.md`), hypervisor scheduling jitter yielded $130.4\text{ ms}$ p99 ($78.8\times$ tail reduction vs. dedicated server); in isolated 50-iteration micro-sweeps without CPU credit preemption, p99 measured $127.9\text{ ms}$ ($77.5\times$ reduction).*

**Comparison Against Full Table Scans (FTS) and Ingestion Throughput Demarcation**:
On the full 2,964,624-row NYC TLC dataset (80% historical baseline of $2,371,699$ rows across 20 Parquet files, $592,925$ stream candidate rows), a local SSD Full Table Scan reads $7.07	ext{ MB}$ of compressed columnar data and requires $3,207.62	ext{ ms}$, whereas Aegis reads **$0.00	ext{ MB}$** of historical storage during commit evaluation and admits exact ground-truth partitions ($335,809$ compliant records admitted, $257,116$ violations quarantined, $100.0\%$ parity). For standard 1,000-row streaming micro-batches, evaluating the micro-batch in-memory with Aegis requires only $1.63	ext{ ms}$, representing a **$1,967	imes$ pre-commit streaming blocking latency reduction** compared to stalling the pipeline on an $O(|D_W|)$ full-table scan of $3,207.62	ext{ ms}$ over historical storage.
*Evaluation Throughput vs. Serialized Ingestion Throughput*: It is vital to distinguish two operational regimes:
1. *Concurrent Read-Locked Evaluation Throughput*: Under multi-threaded stream evaluation ($\S 7.4$), Aegis achieves **$5.78 	imes 10^6	ext{ rows/s}$** across 16 threads in Rust for Steps A–F.
2. *End-to-End Serialized Ingestion Throughput*: When admissions include serialized storage commits (Step H), encrypted spooling, audit ledger signing, and persistent disk writes in DuckDB ($\S 7.7$), sustained end-to-end throughput operates at **$9,053	ext{--}10,720	ext{ rows/s}$**, bounded by persistent disk write sync.
*Timing Floor Setting*: The constant-time response floor $	au_{	ext{floor}}$ ($\S 5.4$) is an optional defense-in-depth against timing side-channels; in our micro-benchmarks, $	au_{	ext{floor}}$ is disabled to report raw execution latency.

---

### 7.4 RQ3: Multi-Threaded Concurrency Scaling (1 to 16 Cores)

Because Stage 2 read evaluation (`SpatialTrie::lookup`) and Stage 1 interval queries (`SubspaceMortonVoidGate::proves_void`) operate over immutable snapshot state guarded by read-shared locks (`RwLock`), concurrent micro-batch evaluations execute in parallel without lock contention. Table 8 and Figure 5(a) report the multi-threaded scaling profile on the 16-vCPU AMD EPYC 7B13 server across $T \in \{1, 2, 4, 8, 16\}$ worker threads.

**Table 8: Multi-Threaded Concurrency Scaling on 16-vCPU AMD EPYC 7B13 ($k = 5, d = 7$)**

| Worker Threads ($T$) | `nyc_taxi` Throughput | `nyc_taxi` Speedup | `nyc_taxi` Parallel Efficiency | `synthetic_zipf` Throughput | `synthetic_zipf` Speedup | `synthetic_zipf` Parallel Efficiency |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1 Thread** | $617,241\text{ rows/s}$ | $1.00\times$ | $100.0\%$ | $592,274\text{ rows/s}$ | $1.00\times$ | $100.0\%$ |
| **2 Threads** | **$1,230,693\text{ rows/s}$** | **$1.99\times$** | **$99.5\%$** | **$1,182,722\text{ rows/s}$** | **$2.00\times$** | **$100.0\%$** |
| **4 Threads** | **$2,453,607\text{ rows/s}$** | **$3.97\times$** | **$99.3\%$** | **$2,269,194\text{ rows/s}$** | **$3.83\times$** | **$95.8\%$** |
| **8 Threads** | **$4,096,161\text{ rows/s}$** | **$6.64\times$** | **$83.0\%$** | **$4,311,349\text{ rows/s}$** | **$7.28\times$** | **$91.0\%$** |
| **16 Threads** | **$5,777,581\text{ rows/s}$** | **$9.36\times$** | **$58.5\%$** | **$5,356,680\text{ rows/s}$** | **$9.04\times$** | **$56.5\%$** |

![Figure 5: Multi-Core Throughput Scaling (1 - 16 Threads) and Batch-Size Latency Profile on AMD EPYC 7B13](figures/fig5_multithreaded_scaling_and_batch_latency.png)
*Figure 5: Empirical performance on 16-vCPU AMD EPYC 7B13: (a) concurrent evaluation throughput scaling from 1 to 16 worker threads on `nyc_taxi` ($5.78 \times 10^6\text{ rows/s}$) and `synthetic_zipf` ($5.36 \times 10^6\text{ rows/s}$); (b) log-log evaluation latency across batch sizes $N \in \{1, \dots, 10^4\}$ and isolation of $78.8\times$ hypervisor scheduling jitter at p99. Vector source: [`fig5_multithreaded_scaling_and_batch_latency.svg`](figures/fig5_multithreaded_scaling_and_batch_latency.svg).*

Aegis exhibits near-ideal linear scaling from 1 to 4 threads ($99.3\%$ parallel efficiency on `nyc_taxi`, crossing the $10^6\text{ rows/s}$ `AEG-PERF-001` target at just 2 threads with $1.23 \times 10^6\text{ rows/s}$) and strong scaling through 8 threads ($6.64\times\text{--}7.28\times$ speedup). Between 8 and 16 threads, throughput reaches **$5.78 \times 10^6\text{ rows/s}$** on `nyc_taxi` and **$5.36 \times 10^6\text{ rows/s}$** on `synthetic_zipf`, as random pointer traversals across L3 cache and DRAM approach memory-channel bandwidth saturation.

---

### 7.5 RQ4: Batch Size Sensitivity and Isolation of Hypervisor Tail-Latency Jitter

Streaming pipelines exhibit diverse commit granularities, ranging from single-event REST RPCs ($N=1$) to bulk ETL micro-batches ($N=10,000$). Table 9 and Figure 5(b) present the latency distribution across five orders of magnitude on the dedicated server host.

**Table 9: Batch-Size Latency Sensitivity Profile on Dedicated Server (`nyc_taxi`, $d = 7, k = 5$)**

| Candidate Batch Size ($N$) | Latency p50 | Latency p90 | Latency p99 | Effective Throughput | Target Operational Workload |
| :---: | :---: | :---: | :---: | :---: | :--- |
| **$1\text{ row}$** | $0.044\text{ ms}$ | $0.048\text{ ms}$ | **$0.057\text{ ms}$** | $22,581\text{ rows/s}$ | Interactive single-record REST / gRPC callouts |
| **$10\text{ rows}$** | $0.059\text{ ms}$ | $0.065\text{ ms}$ | **$0.075\text{ ms}$** | $168,673\text{ rows/s}$ | Edge IoT gateways & low-latency event streams |
| **$100\text{ rows}$** | $0.178\text{ ms}$ | $0.192\text{ ms}$ | **$0.216\text{ ms}$** | $509,112\text{ rows/s}$ | High-frequency Kafka / Kinesis micro-batches |
| **$1,000\text{ rows}$** | $1.631\text{ ms}$ | $1.642\text{ ms}$ | **$1.654\text{ ms}$** | **$613,723\text{ rows/s}$** | Standard Iceberg / Delta Lake streaming commits |
| **$10,000\text{ rows}$** | $16.42\text{ ms}$ | $16.89\text{ ms}$ | **$17.39\text{ ms}$** | $595,876\text{ rows/s}$ | Bulk analytical partition loads |

**Isolation of Hypervisor Scheduling Jitter**:
On the 2-vCPU shared cloud host, median (p50) latency for a 1,000-row batch was $3.55\text{ ms}$, but 99th-percentile (p99) tail latency spiked to $130.4\text{ ms}$ due to host-level hypervisor CPU credit throttling and involuntary context switches. When the identical Rust binary was executed on dedicated AMD EPYC 7B13 cores (`16-vcpu-gcp-vm`), p99 latency at $N=1,000$ dropped to **$1.654\text{ ms}$**—a **$78.8\times$ tail-latency reduction**, with a p99-to-p50 ratio of $1.654 / 1.631 = 1.014$. This confirms that `SpatialTrie` incurs zero internal stop-the-world resize pauses and satisfies the $\le 2.0\text{ ms}$ p99 target (`AEG-PERF-002`).

---

### 7.6 RQ5: Memory Footprint and Prefix Compression Analysis

On the 7-dimensional NYC TLC corpus, the Stage 2 `SpatialTrie` achieves a **$3.30\times$ logical prefix compression ratio** ($558,450$ unique 7-dimensional equivalence classes, which would naively require $558,450 \times 7 = 3,909,150$ scalar cells, are compressed into $1,182,962$ shared trie nodes). Physically, empirical execution on the full 2.96M-row NYC TLC corpus (2,371,699 historical baseline records creating 558,450 active classes) consumes only **$18.64\text{ MB}$ total** (**$35.01\text{ bytes per class}$**) in the release-compiled Rust engine, outperforming our analytical estimate ($63.6\text{ B/class}$, $35.51\text{ MB}$) and delivering a **$3.83\times$ memory reduction** over the $71.48\text{ MB}$ uncompressed flat hash map model. On the 150,000-row slice (85,708 classes), the trie consumes **$5.27\text{ MB}$** ($64.51\text{ B/class}$) compared to $12.56\text{ MB}$ ($153.7\text{ B/class}$) for the hash map. On the real UCI Diabetes corpus (101,766 records, 71,983 classes), the trie consumes **$3.37\text{ MB}$** ($49.16\text{ B/class}$) versus $9.95\text{ MB}$ ($144.9\text{ B/class}$) for the hash baseline ($2.95\times$ advantage). On UCI Adult Census (32,561 records, 21,352 classes), the trie consumes **$2.54\text{ MB}$** ($124.91\text{ B/class}$) versus $3.56\text{ MB}$ ($175.0\text{ B/class}$) for the hash map ($1.40\times$ advantage). All tested real-world datasets comfortably fit inside CPU L3 cache.

---

### 7.7 RQ6: Extended 5,000,000-Row Soak Evaluation, Crash Recovery, and Cold-Start Storage Parity

To evaluate long-horizon memory stability, crash durability (Theorem 5), and emergency spool recovery under sustained streaming load, we executed an extended soak test (`benchmarks/soak_test.py`) against a persistent disk-backed DuckDB table (`soak.duckdb`) on the server host.
*Workload Composition and Reconciliation*:
The soak test evaluated a total of **$50,499$ micro-batches ($5,049,900$ rows)** composed of:
1. **$50,000$ regular stream batches** ($100	ext{ rows/batch} = 5,000,000$ rows) committed to storage.
2. **$499$ intermittently injected fault batches** ($100	ext{ rows/batch} = 49,900$ rows), injected every 100 batches by mocking storage failure to test fail-closed spooling.
3. **199 simulated process crash restarts** executed every 250 batches (gate teardown and `.aegissnap` reload cycles).
*Evaluation Scope*: The soak test intentionally exercises a bounded 2-QI domain (51 active equivalence classes) under continuous high-frequency admissions to rigorously stress atomic snapshot serialization, crash recovery, and verify zero memory leaks across PyArrow/Rust C-data boundaries under persistent disk churn. High-cardinality scaling (up to 558,450 classes) is independently validated in Sections 7.2–7.6.

**Table 10: 5,000,000-Row Streaming Soak Progression Telemetry ([`artifacts/soak_test_server.json`](https://github.com/pkulkarni245/aegis/blob/main/artifacts/soak_test_server.json))**

| Batch Iteration | Cumulative Stream Rows | Crash Restarts | Injected Write Faults | Process RSS (KB) | Process RSS (MB) | RSS Delta vs. 10k Steady State | Sustained Throughput |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$500$ (Warmup)** | $50,100$ | $2$ | $5$ | $275,212\text{ KB}$ | $275.2\text{ MB}$ | — (Buffer pool warming) | $10,720\text{ rows/s}$ |
| **$2,500$** | $250,100$ | $10$ | $25$ | $276,988\text{ KB}$ | $277.0\text{ MB}$ | — (Buffer pool warming) | $10,686\text{ rows/s}$ |
| **$5,000$** | $500,100$ | $20$ | $50$ | $306,208\text{ KB}$ | $306.2\text{ MB}$ | — (Buffer pool warming) | $10,461\text{ rows/s}$ |
| **$10,000$** | $1,000,100$ | $40$ | $100$ | $326,032\text{ KB}$ | $326.0\text{ MB}$ | $0.00\%$ (Baseline plateau) | $10,265\text{ rows/s}$ |
| **$15,000$** | $1,500,100$ | $60$ | $150$ | $327,704\text{ KB}$ | $327.7\text{ MB}$ | $+0.51\%$ | $10,086\text{ rows/s}$ |
| **$20,000$** | $2,000,100$ | $80$ | $200$ | $325,220\text{ KB}$ | $325.2\text{ MB}$ | $-0.25\%$ | $9,933\text{ rows/s}$ |
| **$25,000$** | $2,500,100$ | $100$ | $250$ | $324,924\text{ KB}$ | $324.9\text{ MB}$ | $-0.34\%$ | $9,770\text{ rows/s}$ |
| **$30,000$** | $3,000,100$ | $120$ | $300$ | $334,340\text{ KB}$ | $334.3\text{ MB}$ | $+2.55\%$ | $9,593\text{ rows/s}$ |
| **$35,000$** | $3,500,100$ | $140$ | $350$ | $327,808\text{ KB}$ | $327.8\text{ MB}$ | $+0.54\%$ | $9,433\text{ rows/s}$ |
| **$40,000$** | $4,000,100$ | $160$ | $400$ | $346,316\text{ KB}$ | $346.3\text{ MB}$ | $+6.22\%$ | $9,277\text{ rows/s}$ |
| **$45,000$** | $4,500,100$ | $180$ | $450$ | $338,116\text{ KB}$ | $338.1\text{ MB}$ | $+3.71\%$ | $9,163\text{ rows/s}$ |
| **$50,000$ (Final)** | **$5,000,000$** | **$199$** | **$499$** | **$346,404\text{ KB}$** | **$346.4\text{ MB}$** | **$+6.25\%$** | **$9,053\text{ rows/s}$** |

![Figure 6: Extended 5,000,000-Row Soak Evaluation (50,000 Batches, 199 Crash Restarts, 499 Write Faults)](figures/fig6_soak_test_stability_and_rss.png)
*Figure 6: Extended 50,000-batch (5,000,000-row) streaming soak progression on persistent DuckDB storage across 199 crash restarts and 499 injected write faults, demonstrating a flat steady-state memory RSS plateau ($6.25\%$ variance across the final 4,000,000 rows) and 100% post-soak spool recovery. Vector source: [`fig6_soak_test_stability_and_rss.svg`](figures/fig6_soak_test_stability_and_rss.svg).*

**Memory Stability and Cold-Start Storage Parity Verification**:
1. *Bounded Steady-State Memory Profile*: As shown in Table 10 and Figure 6, process RSS rose from $275.2	ext{ MB}$ to $326.0	ext{ MB}$ during the initial 10,000 batches as DuckDB populated its internal buffer pool cache. Across the subsequent **4,000,000 streaming row admissions** (iterations $10,000 	o 50,000$), RSS remained tightly bounded within a $+6.6\%$ span ($324.9	ext{ MB}$ minimum to $346.4	ext{ MB}$ peak, representing $+6.25\%$ growth relative to the $326.0	ext{ MB}$ 10k baseline), confirming zero memory leaks across PyArrow C-data buffers and the Rust engine.
2. *100% Encrypted Spool Recovery*: All 499 injected write fault batches ($49,900$ rows) were captured in `.aegisspool`. Running `aegis spool drain` decrypted and committed all 499 batches into DuckDB, bringing the physical table to exactly **$5,049,900$ rows** ($5,000,000$ regular stream rows + $49,900$ drained spool rows) at final watermark `50499`, confirming idempotent drain with zero record duplication.
3. *Bidirectional Cold-Start Index Parity (`aegis verify-index`)*: Executing a clean-slate bidirectional index verification against the $5,049,900$ rows in `soak.duckdb` confirmed:
```json
{
  "valid": true,
  "watermark": "50499",
  "classes_checked": 51,
  "overcounted": [],
  "undercounted": [],
  "phantom_trie_classes": []
}
```
proving exact two-sided equivalence class parity (neither overcounting nor undercounting) between the incremental in-memory trie and physical storage after 199 crash restarts.

---

### 7.8 RQ7: Production Microservice Stack and End-to-End Verification

To validate multi-service orchestration ([`docker-compose.yml`](https://github.com/pkulkarni245/aegis/blob/main/docker-compose.yml), [`tests/test_production_services.py`](https://github.com/pkulkarni245/aegis/blob/main/tests/test_production_services.py)), we deployed the containerized Aegis stack comprising `aegis-proxy` (Iceberg REST interceptor on `:8181`), `aegis-reconciler` (background quarantine daemon), `aegis-monitor` (Mode M5 shadow monitor exposing `:9102/metrics`), and Prometheus (`:9090`). The test suite verified: (1) immediate `HTTP 400` rejection of sub-$k$ Iceberg commits ($N=2 < k=3$) with synchronous staging Parquet file deletion prior to socket flush (`AEG-ADP-022`); (2) automatic `HTTP 200` admission of compliant commits ($N=3 \ge k=3$); (3) live Prometheus telemetry scraping (`aegis_rows_evaluated_total`, `aegis_rows_admitted_total`, `aegis_rows_quarantined_total`); and (4) non-intrusive Mode M5 shadow reporting over DuckDB tables.

---

## 8. Engineering Defect Chronicle and Boundary Analysis

A core objective of our formal specification process ([`REQUIREMENTS_SPECIFICATION_v3.md`](https://github.com/pkulkarni245/aegis/blob/main/REQUIREMENTS_SPECIFICATION_v3.md)) was identifying subtle boundary conditions where naive implementations silently violate $FN = 0$. Table 11 summarizes the most instructive defects discovered and resolved during development.

**Table 11: Selected Algorithmic and Systems Defects Uncovered During Formal Verification**

| Defect ID & Component | Root Cause of Vulnerability | Failure Mode if Uncorrected | Architectural Resolution in Aegis |
| :--- | :--- | :--- | :--- |
| **D1: Bit-Interleaving Modulo Truncation Aliasing** | Out-of-bounds numerics produced quantized coordinates $> 2^B - 1$; bit-interleaving truncated high bits ($z \bmod 2^B$). | An extreme outlier (e.g., `age = 500`) aliased onto an in-domain coordinate (`age = 12`), causing a false negative ($FN > 0$). | Monotone clamp quantization to $[0, 2^{16} - 1]$ with unquantized coordinate verification in Step 4 and direct Stage 2 fallback for NULL coordinates. |
| **D2: Shared OOV Hash Modulo Collision** | Unseen categorical strings were mapped via `md5(s) % max_val` or a single shared `<OOV>` counter. | Distinct novel disease codes collided with known categories or pooled counts to self-satisfy $k$. | Bijective dictionary encoding (`PC-6`); novel categories tracked by exact string value (`AEG-NRM-008`). |
| **D3: Ungeneralized Clinical High-Cardinality Collapse** | Raw 5-digit ICD-9 codes and continuous lab counts in `uci_diabetes` left $\vert U \vert \approx 0.995 \vert D_W \vert$. | $99.5\%$ of historical records were singletons ($k=1$), causing $FP \approx 100\%$ on incoming clinical streams. | Enforced monotone Sweeney/HIPAA DGH generalization ($g$), raising non-singleton density from $0.5\%$ to $76.7\%$. |
| **D4: Proxy Staging File Deletion Race** | Rejected Parquet files were unlinked *after* writing the `HTTP 400` response body to the client socket. | Fast clients inspecting the staging directory immediately upon `HTTP 400` receipt observed lingering files. | Enforced synchronous `unlink()` completion prior to sending HTTP response headers in `IcebergProxyHandler`. |

---

## 9. Related Work

**Syntactic Anonymity and Static Partitioning**:
Samarati and Sweeney introduced $k$-anonymity and domain generalization hierarchies <sup>[1, 2, 3]</sup> after demonstrating that 87% of the U.S. population is uniquely identifiable via `(ZIP, birth_date, sex)` <sup>[4]</sup>. Subsequent work established optimal full-domain generalization (Incognito <sup>[6]</sup>), multidimensional kd-tree partitioning (Mondrian <sup>[5]</sup>), and protections against homogeneity and skewness attacks ($\ell$-diversity <sup>[7]</sup>, $t$-closeness <sup>[8]</sup>), as comprehensively surveyed by Fung et al. <sup>[34]</sup>. Unlike these static batch re-publishing algorithms, Aegis operates as an incremental, crash-safe admission gate over immutable lakehouse files without rewriting historical snapshots.

**Streaming and Incremental Privacy-Preserving Data Publishing (PPDP)**:
Byun et al. <sup>[32]</sup> and Xiao and Tao ($m$-invariance <sup>[36]</sup>) studied incremental updates and dynamic republication, while Li et al. <sup>[33]</sup> and Cao et al. (CASTLE <sup>[31]</sup>) proposed delay-constrained sliding windows that buffer streaming tuples in volatile RAM and dynamically merge clusters. As proven in Section 5.2 (ADR 0003), volatile holding windows lose data on crash and leak historical cohort presence via ACK latency; furthermore, dynamically varying cluster intervals across batches breaks downstream SQL schema consistency. Aegis preserves fixed, steward-attested generalization mappings (`PC-3`, `PC-4`) and replaces volatile delay windows with an encrypted durable quarantine store and an idempotent background reconciler.

**Differential Privacy and Sketch-Based Analytics**:
Differential Privacy <sup>[9, 10]</sup> and SQL DP rewriting proxies such as Flex/Chorus <sup>[37]</sup> add calibrated noise to aggregate query results. Similarly, HyperLogLog++ <sup>[20, 21]</sup> and Apache DataSketches <sup>[22]</sup> estimate distinct counts behind an aggregation barrier. Our work complements statistical DP systems by addressing the distinct legal and architectural regime of **row-level microdata publication** in disaggregated lakehouses (Table 1), proving via Theorem 1 why sub-linear sketches cannot be used across a missing aggregation barrier.

**Lakehouse Transaction Protocols and Multi-Dimensional Indexing**:
Delta Lake <sup>[11]</sup>, Apache Iceberg <sup>[12]</sup>, DuckDB <sup>[14]</sup>, and open lakehouse architectures <sup>[45]</sup> rely on per-file min/max zone maps and Z-order space-filling curves <sup>[26, 27]</sup> for query predicate pushdown. Ghinita et al. <sup>[44]</sup> demonstrated space-filling curves for static $k$-anonymity partitioning. While Aoe <sup>[28]</sup>, Yata et al. <sup>[29]</sup>, and Leis et al. (ART <sup>[30]</sup>) developed compact trie indexes for main-memory query processing, Aegis unifies NMI-decomposed spatial void proving (Lemma 2) with a cardinality-ordered adaptive prefix trie and an asymmetric crash-safe watermark commit protocol (Theorem 5) for real-time privacy admission control.

---

## 10. Conclusion and Future Work

This paper presented **Aegis**, an inline admission control engine that prevents privacy drift in incremental analytical data lakehouses with zero historical data file reads. We proved mathematically and verified empirically that native lakehouse metadata approximations—probabilistic sketches, Fréchet-Hoeffding copula bounds, and global 1D Morton intervals—fail under strict $k$-anonymity gating due to semantic inversion (Theorem 1), marginal deficit degeneracy (Theorem 2), and exponential dead-space inflation (Theorem 4). By combining a Stage 1 Subspace Morton Void Gate over NMI cliques with an authoritative Stage 2 Cardinality-Ordered Adaptive Prefix Trie, governed by watermark optimistic concurrency control and an asymmetric crash-safe state transition rule, Aegis guarantees zero false negatives (Invariant I1) and bounded memory overhead ($35.01\text{--}64.51\text{ B/class}$). Empirical evaluations on a 16-vCPU AMD EPYC server demonstrated $1.65\text{ ms}$ p99 batch latency, $5.78 \times 10^6\text{ rows/s}$ concurrent throughput, and 100% cold-start state parity after a 5,000,000-row fault-injected soak test.

Future research directions include: (1) extending `SpatialTrie` leaf entries from scalar `u32` counts to compact frequency arrays `(u32 count, SmallVec<[(u32 sens_val, u32 freq); 4]>)` to compute inline Shannon entropy $H(S) \ge \log \ell$ for $(k, \ell)$-diversity <sup>[7]</sup> and Earth Mover's Distance for $t$-closeness <sup>[8]</sup> with zero algorithmic changes to prefix traversal; (2) cross-table entity composition tracking <sup>[35]</sup> via federated 128-bit entity registries; and (3) SIMD-accelerated Morton bit-interleaving paired with succinct LOUDS/MARISA trie representations <sup>[29]</sup> for billion-class deployments.

---

## Artifact Availability Statement

The complete source code for Aegis (`v0.2.0`), including the Rust workspace ([`crates/aegis-core`](https://github.com/pkulkarni245/aegis/tree/main/crates/aegis-core), [`crates/aegis-py`](https://github.com/pkulkarni245/aegis/tree/main/crates/aegis-py), [`crates/aegis-c`](https://github.com/pkulkarni245/aegis/tree/main/crates/aegis-c)), Python adapters and microservices ([`python/aegis`](https://github.com/pkulkarni245/aegis/tree/main/python/aegis)), C ABI header ([`include/aegis.h`](https://github.com/pkulkarni245/aegis/blob/main/include/aegis.h)), Docker Compose production stack ([`docker-compose.yml`](https://github.com/pkulkarni245/aegis/blob/main/docker-compose.yml)), automated benchmark suite ([`benchmarks/run_protocol.py`](https://github.com/pkulkarni245/aegis/blob/main/benchmarks/run_protocol.py)), and 50,000-iteration soak test harness ([`benchmarks/soak_test.py`](https://github.com/pkulkarni245/aegis/blob/main/benchmarks/soak_test.py)), is published under the MIT License at [https://github.com/pkulkarni245/aegis](https://github.com/pkulkarni245/aegis). All vector (`.svg`) and raster (`.png`) figures for this paper are deterministically generated via [`paper/generate_figures.py`](generate_figures.py) and stored in [`paper/figures/`](figures/).

---

## References

[1] P. Samarati and L. Sweeney, "Protecting privacy when disclosing information: $k$-anonymity and its enforcement through generalization and suppression," *SRI International Technical Report*, 1998.

[2] P. Samarati, "Protecting respondents' identities in microdata release," *IEEE Transactions on Knowledge and Data Engineering (TKDE)*, vol. 13, no. 6, pp. 1010–1027, Nov./Dec. 2001.

[3] L. Sweeney, "$k$-anonymity: A model for protecting privacy," *International Journal of Uncertainty, Fuzziness and Knowledge-Based Systems*, vol. 10, no. 5, pp. 557–570, Oct. 2002.

[4] L. Sweeney, "Simple demographics often identify people uniquely," *Carnegie Mellon University, Data Privacy Working Paper 3*, Pittsburgh, PA, 2000.

[5] K. LeFevre, D. J. DeWitt, and R. Ramakrishnan, "Mondrian multidimensional $k$-anonymity," in *Proc. 22nd IEEE International Conference on Data Engineering (ICDE)*, Atlanta, GA, USA, 2006, pp. 25–35.

[6] K. LeFevre, D. J. DeWitt, and R. Ramakrishnan, "Incognito: Efficient full-domain $k$-anonymity," in *Proc. ACM SIGMOD International Conference on Management of Data*, Baltimore, MD, USA, 2005, pp. 49–60.

[7] A. Machanavajjhala, D. Kifer, J. Gehrke, and M. Venkitasubramaniam, "$\ell$-diversity: Privacy beyond $k$-anonymity," *ACM Transactions on Knowledge Discovery from Data (TKDD)*, vol. 1, no. 1, Art. 3, Mar. 2007.

[8] N. Li, T. Li, and S. Venkatasubramanian, "$t$-closeness: Privacy beyond $k$-anonymity and $\ell$-diversity," in *Proc. IEEE 23rd International Conference on Data Engineering (ICDE)*, Istanbul, Turkey, 2007, pp. 106–115.

[9] C. Dwork, F. McSherry, K. Nissim, and A. Smith, "Calibrating noise to sensitivity in private data analysis," in *Proc. Theory of Cryptography Conference (TCC)*, New York, NY, USA, 2006, pp. 265–284.

[10] C. Dwork and A. Roth, "The algorithmic foundations of differential privacy," *Foundations and Trends in Theoretical Computer Science*, vol. 9, no. 3–4, pp. 211–407, 2014.

[11] M. Armbrust et al., "Delta Lake: High-performance ACID table storage over cloud object stores," *Proceedings of the VLDB Endowment (PVLDB)*, vol. 13, no. 12, pp. 3411–3424, Aug. 2020.

[12] Apache Software Foundation, "Apache Iceberg Table Format Specification v2 and REST Catalog OpenAPI Specification," https://iceberg.apache.org/spec/, 2024.

[13] Apache Software Foundation, "Apache Parquet Columnar File Format and Page Index Specification," https://parquet.apache.org/docs/file-format/, 2024.

[14] M. Raasveldt and H. Mühleisen, "DuckDB: An embeddable analytical database," in *Proc. ACM SIGMOD International Conference on Management of Data*, Amsterdam, Netherlands, 2019, pp. 1981–1984.

[15] U.S. Department of Health and Human Services (HHS), "Guidance Regarding Methods for De-identification of Protected Health Information in Accordance with the Health Insurance Portability and Accountability Act (HIPAA) Privacy Rule (45 CFR § 164.514)," Nov. 2012.

[16] European Parliament and Council of the European Union, "Regulation (EU) 2016/679 on the protection of natural persons with regard to the processing of personal data (General Data Protection Regulation — GDPR), Recital 26 and Article 17," *Official Journal of the European Union*, vol. L 119, pp. 1–88, May 2016.

[17] Centers for Medicare & Medicaid Services (CMS), "CMS Cell Size Suppression Policy for Research Identifiable and Public Use Files," *U.S. Department of Health and Human Services*, 2020.

[18] B. H. Bloom, "Space/time trade-offs in hash coding with allowable errors," *Communications of the ACM*, vol. 13, no. 7, pp. 422–426, Jul. 1970.

[19] B. Fan, D. G. Andersen, M. Kaminsky, and M. D. Mitzenmacher, "Cuckoo Filter: Practically better than Bloom," in *Proc. 10th ACM International Conference on Emerging Networking Experiments and Technologies (CoNEXT)*, Sydney, Australia, 2014, pp. 75–88.

[20] P. Flajolet, É. Fusy, O. Gandouet, and F. Meunier, "HyperLogLog: The analysis of a near-optimal cardinality estimation algorithm," in *Proc. Conference on Analysis of Algorithms (AofA)*, Juan-les-Pins, France, 2007, pp. 127–146.

[21] S. Heule, M. Nunkesser, and A. Hall, "HyperLogLog in practice: Algorithmic engineering of a state of the art cardinality estimation algorithm," in *Proc. 16th International Conference on Extending Database Technology (EDBT)*, Genoa, Italy, 2013, pp. 683–692.

[22] A. Dasgupta, K. J. Lang, L. Rhodes, and J. Thaler, "A framework for estimating stream expression cardinalities," in *Proc. 19th International Conference on Database Theory (ICDT)*, Bordeaux, France, 2016, pp. 6:1–6:17.

[23] G. Cormode and S. Muthukrishnan, "An improved data stream summary: The Count-Min sketch and its applications," *Journal of Algorithms*, vol. 55, no. 1, pp. 58–75, Apr. 2005.

[24] A. Sklar, "Fonctions de répartition à $n$ dimensions et leurs marges," *Publications de l'Institut de Statistique de l'Université de Paris*, vol. 8, pp. 229–231, 1959.

[25] M. Fréchet, "Sur les tableaux de corrélation dont les marges sont données," *Annales de l'Université de Lyon, Sciences Mathématiques et Astronomie*, vol. 14, pp. 53–77, 1951.

[26] G. M. Morton, "A computer oriented geodetic data base and a new technique in file sequencing," *IBM Ltd., Ottawa, Canada, Technical Report*, Mar. 1966.

[27] H. Samet, *Foundations of Multidimensional and Metric Data Structures*. San Francisco, CA, USA: Morgan Kaufmann, 2006.

[28] J. Aoe, "An efficient digital search algorithm by using a double-array structure," *IEEE Transactions on Software Engineering*, vol. 15, no. 9, pp. 1066–1077, Sep. 1989.

[29] S. Yata, M. Oono, K. Morita, M. Fuketa, T. Sumitomo, and J. Aoe, "A compact static double-array keeping character codes," *Information Processing & Management*, vol. 43, no. 1, pp. 237–247, Jan. 2007.

[30] V. Leis, A. Kemper, and T. Neumann, "The Adaptive Radix Tree: ARTful indexing for main-memory databases," in *Proc. IEEE 29th International Conference on Data Engineering (ICDE)*, Brisbane, Australia, 2013, pp. 38–49.

[31] J. Cao, B. Carminati, E. Ferrari, and K.-L. Tan, "CASTLE: Continuously anonymizing data streams," *IEEE Transactions on Dependable and Secure Computing (TDSC)*, vol. 8, no. 3, pp. 337–352, May/Jun. 2011.

[32] J.-W. Byun, Y. Sohn, E. Bertino, and N. Li, "Secure anonymization for incremental datasets," in *Proc. 3rd VLDB Workshop on Secure Data Management (SDM)*, Seoul, Korea, 2006, pp. 48–63.

[33] J. Li, B. C. Ooi, and W. Wang, "Anonymizing streaming data for privacy protection," in *Proc. IEEE 24th International Conference on Data Engineering (ICDE)*, Cancún, Mexico, 2008, pp. 1367–1369.

[34] B. C. M. Fung, K. Wang, R. Chen, and P. S. Yu, "Privacy-preserving data publishing: A survey of recent developments," *ACM Computing Surveys (CSUR)*, vol. 42, no. 4, Art. 14, Jun. 2010.

[35] S. R. Ganta, S. P. Kasiviswanathan, and A. Smith, "Composition attacks and auxiliary information in data privacy," in *Proc. 14th ACM SIGKDD International Conference on Knowledge Discovery and Data Mining*, Las Vegas, NV, USA, 2008, pp. 265–273.

[36] X. Xiao and Y. Tao, "M-Invariance: Towards privacy preserving re-publication of dynamic datasets," in *Proc. ACM SIGMOD International Conference on Management of Data*, Beijing, China, 2007, pp. 689–700.

[37] N. Johnson, J. P. Near, and D. Song, "Towards practical differential privacy for SQL queries," *Proceedings of the VLDB Endowment (PVLDB)*, vol. 11, no. 5, pp. 526–539, Jan. 2018.

[38] B. Becker and R. Kohavi, "Adult Census Income Dataset," *UCI Machine Learning Repository*, https://doi.org/10.24432/C5XW20, 1996.

[39] B. Strack et al., "Impact of HbA1c measurement on hospital readmission rates: Analysis of 70,000 clinical database patient records," *BioMed Research International*, vol. 2014, Art. 781670, 2014.

[40] New York City Taxi and Limousine Commission (NYC TLC), "TLC Yellow Taxi Trip Record Data," https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page, 2024.

[41] A. Tockar, "Riding with the stars: Passenger privacy in the NYC taxicab dataset," *Neustar Research Report*, Sep. 2014.

[42] E. A. Lopez-Rojas, A. Elmir, and S. Axelsson, "PaySim: A financial mobile money simulator for fraud detection," in *Proc. 28th European Modeling and Simulation Symposium (EMSS)*, Larnaca, Cyprus, 2016, pp. 249–255.

[43] W. Hoeffding, "Masstabinvariante Korrelationstheorie," *Schriften des Mathematischen Seminars und des Instituts für Angewandte Mathematik der Universität Berlin*, vol. 5, no. 3, pp. 181–233, 1940.

[44] G. Ghinita, P. Kalnis, and M. Kantarcioglu, "Fast space-filling curve based algorithms for $k$-anonymity," in *Proc. ACM SIGMOD International Conference on Management of Data*, Beijing, China, 2007, pp. 279–290.

[45] M. Armbrust, A. Ghodsi, R. Xin, and M. Zaharia, "Lakehouse: A new generation of open data platforms that unify data warehousing and advanced analytics," in *Proc. 11th Conference on Innovative Data Systems Research (CIDR)*, Chaminade, CA, USA, 2021.

[46] C. Dwork, M. Naor, T. Pitassi, and G. N. Rothblum, "Differential privacy under continual observation," in *Proc. 42nd ACM Symposium on Theory of Computing (STOC)*, Cambridge, MA, USA, 2010, pp. 715–724.

[47] Texas Department of State Health Services, "Texas Hospital Inpatient Discharge Public Use Data File (PUDF)," https://www.dshs.texas.gov/center-health-statistics/texas-health-care-information-collection, 2024.
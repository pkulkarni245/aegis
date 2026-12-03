#!/usr/bin/env python3
"""Apply comprehensive deep revisions to paper/AEGIS_RESEARCH_PAPER.md."""

from pathlib import Path

def replace_block(text, start_marker, end_marker, new_block, include_end=False):
    start = text.find(start_marker)
    if start == -1:
        raise ValueError(f"Start marker not found: {start_marker[:50]}")
    if end_marker:
        end = text.find(end_marker, start)
        if end == -1:
            raise ValueError(f"End marker not found: {end_marker[:50]}")
        if include_end:
            end += len(end_marker)
    else:
        end = len(text)
    return text[:start] + new_block + text[end:]

def main():
    path = Path(__file__).resolve().parent / "AEGIS_RESEARCH_PAPER.md"
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # 1. Update Title and Abstract
    title_start = "# "
    abstract_end = "\n\n**Index Terms**"
    new_title_abstract = """# Zero-I/O Admission Control for Real-Time Lakehouse Privacy: The Aegis Architecture

**Author**: [Pavan Kulkarni](https://pavankulkarni.com)  
**Software Artifact**: [https://github.com/pkulkarni245/aegis](https://github.com/pkulkarni245/aegis) (Release `v0.2.0`, MIT License)  
**Date**: October 2026  

---

## Abstract

Enterprise analytical data lakehouses built on open table formats such as Apache Iceberg <sup>[12]</sup> and Delta Lake <sup>[11]</sup> continuously ingest streaming micro-batches into publication-boundary tables that must maintain statutory $k$-anonymity <sup>[1, 2, 3]</sup> for secondary research, clinical epidemiology, and longitudinal analytics. While initial historical snapshots are scrubbed and audited prior to release, subsequent incremental appends and regulatory record erasures induce *privacy drift*: arriving low-multiplicity cohorts enter durable storage before reaching threshold $k$ (*admission drift*)—creating an immediate re-identification exposure window—or deletions erode previously compliant equivalence classes below $k$ (*retraction erosion*). Enforcing $k$-anonymity at stream commit time via full table scans over remote Parquet files incurs $O(\\vert D_W \\vert)$ network I/O, violating streaming ingestion latency budgets. Conversely, maintaining flat in-memory exact hash maps yields zero storage I/O at commit time but incurs high memory footprint ($128\\text{--}154\\text{ B/class}$) and requires expensive full-table scans for hierarchical prefix rollups and retraction audits.

In this paper, we first establish four formal impossibility and negative results demonstrating why native lakehouse metadata structures and approximate summaries cannot serve as sound commit-time privacy gates. Specifically, we prove that: (1) sub-linear probabilistic sketches suffer an unavoidable trade-off between semantic inversion (overestimating sketches admit novel singletons, $FN > 0$) and utility collapse (conservative fail-closed summaries have additive error $\\sigma \\approx N/m \\gg k$, rejecting $\\approx 100\\%$ of compliant batches); (2) analytical Fréchet-Hoeffding copula lower bounds <sup>[24, 25, 43]</sup> degenerate identically to zero ($\\mathcal{L} \\equiv 0$) in sparse quasi-identifier spaces where $\\sum_{i=1}^d (1 - P(A_i)) \\ge 1$; (3) 1D Morton (Z-order) bounding intervals <sup>[26]</sup> suffer exponential dead-space inflation ($\\rho \\le \\mathcal{O}(N \\cdot 2^{-(B-1)d})$), which Aegis resolves through exact axis-aligned box refinement; and (4) negative spatial bounds soundly prove historical absence ($c_{\\text{hist}}^W(t) = 0$).

To resolve these challenges, we present **Aegis**, an inline admission control engine that enforces commit-time $k$-anonymity with zero historical storage reads. Aegis couples a **Stage 1 Subspace Morton Void Gate**—which partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \\le 3$) over monotone generalized file bounds $[g(\\min_f), g(\\max_f)]$ with exact Cartesian box refinement—with an authoritative **Stage 2 Cardinality-Ordered Adaptive Prefix Trie** (`SpatialTrie`). By exploiting prefix sharing across correlated attributes, `SpatialTrie` reduces memory consumption by $45.7\\%\\text{--}58.0\\%$ ($35.01\\text{--}64.51\\text{ B/class}$) over flat hash maps, keeping multi-million-row equivalence class spaces resident in CPU cache while enabling $O(d)$ hierarchical prefix rollups and retraction audits. The engine is governed by optimistic concurrency control (OCC) watermark verification, an asymmetric crash-safe state transition rule (*Increment-After-Commit* for admissions, *Decrement-Before-Commit* for retractions) guaranteeing $\\mathtt{trie\\_count}(t) \\le c_{\\text{hist}}^W(t)$ across arbitrary process crashes, and an AES-256-GCM encrypted snapshot lifecycle paired with isolated durable quarantine and deterministic reconciliation. Evaluated across real and synthetic datasets on a 16-vCPU AMD EPYC server, Aegis constructs baseline indexes in $0.064\\text{--}0.117\\text{ s}$, evaluates 1,000-row micro-batch commits at $1.65\\text{ ms}$ p99 latency with zero historical storage I/O ($1,967\\times$ lower latency than full table scans), scales to $5.78 \\times 10^6\\text{ rows/s}$ across 16 threads, and survives a 5,000,000-row fault-injected streaming soak test across 199 crash restarts and 499 write faults with zero compliance slips, a flat steady-state memory RSS plateau ($6.25\\%$ baseline variance, $+6.6\\%$ peak span), and 100% cold-start index parity."""

    content = replace_block(content, title_start, abstract_end, new_title_abstract)
    print("1. Title and Abstract updated.")

    # 2. Table 2 Update (Taxonomy)
    tbl2_start = "**Table 2: Taxonomy of Candidate Commit-Time Privacy Gating Paradigms**"
    tbl2_end = "\n\n### 1.4 Contributions"
    new_table_2 = """**Table 2: Taxonomy of Candidate Commit-Time Privacy Gating Paradigms**

| Enforcement Paradigm | Commit I/O | False Negatives ($FN$) | False Positives ($FP$) | Primary Trade-Off / Failure Mode in Disaggregated Lakehouses |
| :--- | :---: | :---: | :---: | :--- |
| **Full Table Scan (`GROUP BY`)** | $O(\\vert D_W \\vert)$ | $0.0\%$ | $0.0\%$ | Prohibitive S3/Parquet scan latency ($>3\\text{ s}$ local, minutes on cloud object storage) |
| **1D Manifest Min/Max (MaxEnt)** | $0\\text{ B}$ | $0.0\%$ | $100.0\%$ | Ignores cross-column mutual information; overestimates state space by up to $2,697\\times$ |
| **Bloom / Cuckoo / Count-Min <sup>[18, 19, 23]</sup>** | $0\\text{ B}$ | $>0.0\%$ (Unsafe) | $0.0\%$ | One-sided hash collision overestimation admits novel singletons (Theorem 1) |
| **Fail-Closed Sketches (Misra-Gries / $\\hat{c}-3\\sigma$)** | $0\\text{ B}$ | $0.0\%$ | $\\approx 100.0\%$ | Additive error quantum $\\sigma \\approx N/m \\gg k=5$ forces lower bound to 0, destroying utility |
| **Fréchet-Hoeffding Copulas <sup>[24, 25]</sup>** | $0\\text{ B}$ | $0.0\%$ | $100.0\%$ | Lower bound collapses identically to $\\mathcal{L} \\equiv 0$ in sparse spaces (Theorem 2) |
| **Morton Bounds Alone (No Box Refinement)** | $0\\text{ B}$ | $94\\%\\text{--}100\%$ (Unsafe) | $0.0\%$ | Dead-space inflation $\\rho = \\mathcal{O}(N \\cdot 2^{-(B-1)d})$ permits Cartesian spoofing (Theorem 4) |
| **Exact In-Memory Hash Map (`AHashMap`)** | $0\\text{ B}$ | $0.0\%$ | $0.0\%$ | High memory footprint ($128\\text{--}154\\text{ B/class}$); $O(|U|)$ full scan for prefix rollups and retraction audits |
| **Aegis Dual-Stage Spatial-Trie** | **$0\\text{ B}$** | **$0.0\%$ (Proven)** | **$0.0\%$** | **Exact admission safety (Invariant I1) with $45.7\\%\\text{--}58.0\\%$ memory compression ($35.01\\text{--}64.51\\text{ B/class}$) and $O(d)$ prefix agility** |"""

    content = replace_block(content, tbl2_start, tbl2_end, new_table_2)
    print("2. Table 2 updated.")

    # 3. Section 1.4 Contributions
    contrib_start = "### 1.4 Contributions"
    contrib_end = "\n\n---\n\n## 2. Preliminaries"
    new_contrib = """### 1.4 Contributions

This paper makes four primary contributions:
1. **Formal Impossibility and Negative Results for Metadata-Only Gating ($\S 3$)**: We formulate and prove four theorems characterizing the behavior of database metadata structures under $k$-anonymity admission control: *Sketch Semantic Inversion and Utility Collapse* (Theorem 1), *Fréchet-Hoeffding Copula Lower-Bound Collapse* (Theorem 2), *Morton Negative-Space Soundness* (Theorem 3), and *Morton Dead-Space Inflation* (Theorem 4). We validate each theorem empirically across demographic, clinical, financial, and mobility benchmarks.
2. **Dual-Stage Spatial-Trie Index Architecture ($\S 4$)**: Based on *Subspace Projection Monotonicity* (Lemma 2), we design a two-stage evaluation engine in Rust (`crates/aegis-core`). Stage 1 partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \le 3$) and queries monotone generalized file bounds $[g(\min_f), g(\max_f)]$ with exact Cartesian box refinement to prove $c_{\text{hist}}^W(t) = 0$. Stage 2 maintains exact equivalence-class frequencies in a cardinality-ordered adaptive prefix trie (`SpatialTrie`). Compared to exact in-memory hash maps (`AHashMap`), `SpatialTrie` reduces memory consumption by $45.7\%\text{--}58.0\%$ ($35.01\text{--}64.51\text{ B/class}$) and enables $O(d)$ hierarchical prefix rollups and retraction audits.
3. **Crash-Safe Watermark Commit Protocol and Quarantine Lifecycle ($\S 5$)**: We formalize a correctness model (Invariants I1–I4 under Preconditions PC-1–PC-7) featuring an asymmetric state transition rule (*Increment-After-Commit* for admissions, *Decrement-Before-Commit* for deletions) that guarantees $\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$ across arbitrary process crash states (Theorem 5). We further design an AES-256-GCM encrypted quarantine store, an idempotent background reconciler that promotes delayed cohorts via deterministic content-addressed batch IDs (`release-<sha256>`), a SHA-256 hash-chained and Ed25519-signed audit ledger, and active defenses against Sybil cohort stuffing and timing side-channels.
4. **Multi-Engine Implementation and Empirical Evaluation ($\S 6\text{--}\S 8$)**: To the best of our knowledge, Aegis is the first system to unify spatial void proving, adaptive prefix indexing, and crash-safe watermark commit protocols for lakehouse privacy admission control. We implement Aegis across DuckDB, Delta Lake, Oracle, and an Apache Iceberg REST Catalog proxy. On a 16-vCPU AMD EPYC server, Aegis achieves $0.104\text{ s}$ index build time on NYC TLC data, $1.65\text{ ms}$ p99 evaluation latency for 1,000-row batches ($78.8\times$ lower tail latency than burstable cloud vCPUs), $5.78 \times 10^6\text{ rows/s}$ concurrent throughput, and 100% state parity across a 5,000,000-row soak test with 199 crash restarts and 499 injected write faults."""

    content = replace_block(content, contrib_start, contrib_end, new_contrib)
    print("3. Section 1.4 Contributions updated.")

    # 4. Section 2.1 Scope & Operations
    sec2_scope_start = "**Snapshot Differencing and Publication Boundary Scope**:"
    sec2_scope_end = "\n\n### 2.2 Subject Multiplicity Models"
    new_sec2_scope = """**Snapshot Differencing, Operational Workloads, and Publication Boundary Scope**:
Aegis functions as an inline admission gate guaranteeing **per-snapshot $k$-anonymity** for every committed table state $D_W$.
1. *Lakehouse Operations (`UPDATE`, `MERGE`, and `OPTIMIZE`)*: Standard lakehouse operations are fully supported within this transactional model. An `UPDATE` or `MERGE` operation is evaluated as an atomic composite pair: a retraction of the old tuple representation (Step I Decrement-Before-Commit) followed by an admission evaluation of the updated tuple (Step H Increment-After-Commit). Physical file rewrites (`OPTIMIZE`, compaction, or clustering) are idempotent metadata reorganizations: because they preserve row content, they alter file bounding boxes in Stage 1 but leave Stage 2 equivalence-class counts and watermark sequence counters strictly unchanged.
2. *Publication Boundary Scope and Differential Attacks*: If an external adversary possessed continuous, real-time read access to raw lakehouse transaction feeds (e.g., Iceberg commit manifests or Delta CDF logs) at single-micro-batch granularity, computing consecutive differences $\Delta D_W = D_W \setminus D_{W-1}$ could isolate admitted cohorts. In production deployments, publication-boundary tables decouple internal real-time streaming admission from external release cadences: while Aegis guarantees that every committed snapshot $D_W$ is $k$-anonymous in its entirety, external secondary researchers query vacuumed, coalesced periodic releases (or query views with release coalescing) rather than observing raw per-micro-batch transaction feeds."""

    content = replace_block(content, sec2_scope_start, sec2_scope_end, new_sec2_scope)
    print("4. Section 2.1 Scope & Operations updated.")

    # 5. Section 2.2 Memory scaling clarification
    sec2_entity_start = "1. **`ENTITY` Subject Model"
    sec2_entity_end = "\n\n$$\nc_{\\text{hist}}^W(t) = \\left|"
    new_sec2_entity = """1. **`ENTITY` Subject Model (Default when a pseudonymous subject token exists)**: Each row $r$ carries a stable pseudonymous subject key $e(r)$ (e.g., `TOK-9A8B7C6D`, hashed internally via XXH3 to a 128-bit identifier, where collision probability across $10^9$ entities is $< 10^{-20}$). Under `ENTITY` mode, `EntityBookkeeper` (`crates/aegis-core/src/entity.rs`) tracks `(entity_id, leaf_id) -> count`, so memory consumption scales with the number of distinct `(entity, class)` pairs rather than scalar class counts alone. For any equivalence class $t \in \Omega_Q$ in table state $D_W$ at watermark $W$, the historical multiplicity is the cardinality of distinct entities:"""

    content = replace_block(content, sec2_entity_start, sec2_entity_end, new_sec2_entity)
    print("5. Section 2.2 Entity text updated.")

    # 6. Section 2.3 Invariants & FP semantics
    sec2_inv_start = "- **Invariant I3 (Bounded Erosion Detection)**:"
    sec2_inv_end = "\n\nInvariant I1 holds provably if and only if Preconditions"
    new_sec2_inv = """- **Invariant I3 (Bounded Erosion Detection)**: Any record deletion $\Delta D^-$ from the protected table that reduces an admitted equivalence class from $c_{\text{hist}}^W(t) \ge k$ to $1 \le c_{\text{hist}}^{W+1}(t) < k$ is deterministically detected and logged as a tamper-evident erosion event within a bounded detection interval (synchronously upon `retract()` execution, or within a configurable audit window $T_{\text{audit}}$ during background reconciler passes).
- **Invariant I4 (Fail-Closed Operation)**: Whenever a cohort's compliance verdict cannot be soundly established under Preconditions PC-1 through PC-7, zero rows of that cohort are written to the protected table; records are diverted to the isolated quarantine store (for sub-$k$ or invalid rows) or the AES-256-GCM encrypted emergency spool (for engine or storage faults).

**Retraction Erosion Remediation and False-Positive Semantics**:
Invariant I3 guarantees bounded detection and cryptographic audit logging. When an authorized deletion reduces a class from $k$ to $k-1$, Aegis intentionally logs a tamper-evident audit alert rather than automatically cascade-deleting the remaining $k-1$ innocent rows. In clinical trials, epidemiological registries, and longitudinal healthcare databases, automatically deleting un-consented records of other patients creates silent data corruption and destroys longitudinal cohort integrity. Instead, Aegis surfaces the tamper-evident audit alert to data stewards, who can selectively re-generalize, suppress, or replenish the cohort via administrative intervention.
*Precision on False Positives ($FP$)*: In normal steady-state operation under PC-1–PC-7, Aegis guarantees $FP = 0.0\%$. In the rare event of an ungraceful crash prior to snapshot flush, Theorem 5's asymmetric mutation guarantees undercounting ($\mathtt{trie\_count} \le c_{\text{hist}}$). This undercount is strictly fail-closed: it may induce temporary, transient false quarantines for borderline classes until the next watermark advance or reconciliation pass restores exact counts, but it strictly prevents false admissions ($FN = 0$)."""

    content = replace_block(content, sec2_inv_start, sec2_inv_end, new_sec2_inv)
    print("6. Section 2.3 Invariants updated.")

    # 7. Section 3.2 Theorem 1 formulation
    thm1_start = "### 3.2 Theorem 1: Inadmissibility of Sub-Linear Probabilistic Sketches"
    thm1_end = "\n\n*Proof.* Consider a novel singleton candidate record"
    new_thm1 = """### 3.2 Theorem 1: Inadmissibility of Sub-Linear Probabilistic Sketches and Utility Collapse

A natural alternative is to embed membership or frequency sketches—Bloom filters <sup>[18]</sup>, Cuckoo filters <sup>[19]</sup>, Count-Min sketches <sup>[23]</sup>, or HyperLogLog++ / Theta sketches <sup>[20, 21, 22]</sup>—into Iceberg Puffin metadata files and query them at commit time to estimate $c_{\text{hist}}^W(t)$.

**Theorem 1 (Sketch Incompatibility, Semantic Inversion, and Utility Collapse).** *Let $\mathcal{S}$ be any sub-linear summary of size $m \ll |U|$ bits or registers with collision probability $\epsilon > 0$ or cardinality estimation standard error $\sigma > 0$. When deployed as an admission gate for incoming batches where local batch multiplicity $c_{\text{adm}}(t) < k$:*
1. *Any unbiased or overestimating estimator (Bloom, Cuckoo, Count-Min, or raw Theta Horvitz-Thompson) incurs a strictly positive probability of compliance false negatives ($P(\text{FN}_{\text{gate}}) > 0$), admitting illegal singletons.*
2. *Any strictly underestimating or conservative lower-confidence estimator (Misra-Gries <sup>[44]</sup> or Theta lower confidence bound $\hat{c} - z_{\delta}\sigma$) avoids false negatives ($FN = 0$) but suffers additive error $\sigma = \Omega(N/m) \gg k$, forcing the lower bound to zero for almost all compliant classes and collapsing utility ($FP \approx 100\%$).*
*Consequently, any summary capable of sound admission control ($FN = 0$) without utility collapse ($FP < 1$) requires memory scaling with the active support $\Omega(|U|)$.*"""

    content = replace_block(content, thm1_start, thm1_end, new_thm1)
    print("7. Section 3.2 Theorem 1 updated.")

    # 8. Section 3.4 Theorem 4 dead space and refinement
    thm4_start = "**Theorem 4 (Morton Dead-Space Inflation and Exponential Density Decay).**"
    thm4_end = "\n\n---"
    # Find next section start
    thm4_end_marker = "\n\n---\n\n## 4. Dual-Stage Spatial-Trie Index Architecture"
    new_thm4 = """**Theorem 4 (Morton Dead-Space Inflation and Exponential Density Decay).** *In a $d$-dimensional discretized space $\Omega_B = \{0, \dots, 2^B - 1\}^d$, let $f$ be a data file of $N$ records whose bounding box spans across the primary dyadic division of the domain (containing at least one tuple $\mathbf{x}^{(1)} = \mathbf{0}$ with $Z(\mathbf{x}^{(1)}) = 0$ and at least one tuple $\mathbf{x}^{(2)}$ with most significant bit set along dimension $m$, $Z(\mathbf{x}^{(2)}) \ge 2^{(B-1)d + (m-1)}$). The 1D Morton bounding interval span satisfies $|I_f| = Z_{\max}(f) - Z_{\min}(f) + 1 \ge 2^{(B-1)d} + 1$, and the density ratio $\rho$ of occupied points in $f$ to $|I_f|$ decays exponentially with dimension $d$:*

$$
\rho = \frac{|\{Z(g(r)) \mid r \in f\}|}{|I_f|} \le \frac{N}{2^{(B-1)d} + 1} = \mathcal{O}\left(N \cdot 2^{-(B-1)d}\right) \tag{13}
$$

*Proof.* By Eq. (11), setting the most significant bit ($j = B-1$) of dimension $m \ge 1$ adds $2^{(B-1)d + (m-1)} \ge 2^{(B-1)d}$ to the Morton scalar code. Because $\mathbf{x}^{(2)}$ has its most significant bit set along dimension $m$, $Z_{\max}(f) \ge Z(\mathbf{x}^{(2)}) \ge 2^{(B-1)d}$. With $\mathbf{x}^{(1)} = \mathbf{0}$, $Z_{\min}(f) = 0$. Therefore, the bounding interval span satisfies:

$$
|I_f| = Z_{\max}(f) - Z_{\min}(f) + 1 \ge 2^{(B-1)d} - 0 + 1 = 2^{(B-1)d} + 1 \tag{14}
$$

Because $f$ contains at most $N$ distinct records, the occupied fraction of the scalar bounding interval is bounded by $\rho \le \frac{N}{2^{(B-1)d} + 1} = \mathcal{O}\left(N \cdot 2^{-(B-1)d}\right)$. $\blacksquare$

**The Cartesian Spoof Vulnerability and Step 4 Box Refinement**: For $B = 16$ bits and $d = 7$ dimensions, $2^{(B-1)d} = 2^{105} \approx 4.05 \times 10^{31}$. As depicted in Figure 2(c), the 1D interval $[Z_{\min}(f), Z_{\max}(f)]$ weaves across disconnected empty quadrants of $\Omega_B$. An adversary—or natural data drift—can construct a synthetic tuple $x^* = (q_{1,A}, q_{2,B}, \dots, q_{d,A})$ by combining marginal values that appear frequently in separate historical clusters $A$ and $B$ but have never co-occurred ($c_{\text{hist}}^W(x^*) = 0$). Because $Z(x^*)$ lies numerically between $Z(A)$ and $Z(B)$, a naive 1D interval test alone fails to reject $x^*$, yielding a **94.0% to 100.0% slip rate**.
*Aegis Resolution*: Aegis eliminates this vulnerability through **two-step refinement** ($\S 4.2$). The Morton interval $[Z(\mathbf{L}'), Z(\mathbf{U}')]$ is used strictly as a fast candidate file filter; candidate matches must then pass **Step 4 Exact Axis-Aligned Box Refinement**:
$$\mathbf{x} \in \prod_{i=1}^d [L_{f,i}', U_{f,i}'] \iff \forall i \in \{1, \dots, d\}: L_{f,i}' \le g_i(\nu_i(x_i)) \le U_{f,i}'$$
If $\mathbf{x}$ falls outside the bounding box for even a single coordinate, it is soundly eliminated. Points falling within overlapping file boxes are then authoritatively verified by Stage 2's exact prefix trie, completely eliminating Cartesian spoof slips ($0.0\%$ slip rate)."""

    content = replace_block(content, thm4_start, thm4_end_marker, new_thm4)
    print("8. Section 3.4 Theorem 4 updated.")

    # 9. Section 4.1 Reclassify Theorem 5 to Lemma 2
    thm5_start = "### 4.1 Theorem 5: Subspace Projection Monotonicity and NMI Clique Decomposition"
    thm5_end = "\n\n*Proof.* For a fixed table state"
    new_thm5 = """### 4.1 Lemma 2: Subspace Projection Monotonicity and NMI Partitioning

To mitigate the exponential dead space of Theorem 4, Aegis partitions the orderable quasi-identifier attributes $Q_{\text{ord}} \subseteq Q$ (numeric, temporal, and discrete ordered dimensions; categorical strings bypass Stage 1 and are indexed directly by Stage 2) into $m$ low-dimensional **subspace cliques** $\mathcal{C} = \{S_1, S_2, \dots, S_m\}$ such that $\bigcup_{j=1}^m S_j = Q_{\text{ord}}$ and $1 \le |S_j| \le 3$. This decomposition is justified by the following monotonicity property:

**Lemma 2 (Subspace Projection Monotonicity).** *For any quasi-identifier set $Q$, any non-empty subset $S \subseteq Q$, and any equivalence class tuple $t \in \Omega_Q$, let $\pi_S(t)$ denote the coordinate projection of $t$ onto the attributes in $S$. At any storage watermark $W$, the historical multiplicity satisfies:*

$$
c_{\text{hist}, Q}^W(t) \le c_{\text{hist}, S}^W(\pi_S(t)) \tag{15}
$$

*Consequently, if there exists any clique $S_j \in \mathcal{C}$ for which $c_{\text{hist}, S_j}^W(\pi_{S_j}(t)) = 0$, then $c_{\text{hist}, Q}^W(t) \equiv 0$ strictly.*"""

    content = replace_block(content, thm5_start, thm5_end, new_thm5)
    print("9. Section 4.1 Lemma 2 updated.")

    # 10. Section 4.2 Clustered vs Unclustered Sensitivity
    stage1_roles_start = "**Why Stage 1 Remains Essential alongside an In-Memory Stage 2 Trie**:"
    new_stage1_roles = """**Empirical Impact of Physical File Layout (Clustered vs. Unclustered Writes)**:
The void-proving effectiveness of Stage 1 depends directly on the tightness of file bounding boxes. In our benchmarks (`test_clustered_writes_knockout_comparison`):
- *Unclustered / Time-Ordered Ingestion*: When incoming records arrive in arbitrary order, each row group spans wide coordinate intervals ($[\min, \max]$ spans almost the full domain). Consequently, bounding boxes overlap heavily, and Stage 1 void proofs drop to $0.0\%$. In this scenario, Stage 1 safely passes all candidate rows to Stage 2 without false rejections ($FN = 0$).
- *Clustered / Z-Ordered Ingestion (`OPTIMIZE ZORDER`)*: When data files are clustered or sorted along quasi-identifier dimensions (standard practice in modern Delta Lake and Iceberg deployments), row-group bounding boxes become tight and disjoint. In this regime, Stage 1 achieves a **$100.0\\%$ knockout rate** on out-of-domain and void queries, completely bypassing Stage 2 with zero in-memory trie touches.

**Why Stage 1 Remains Essential alongside an In-Memory Stage 2 Trie**:
Even though Stage 2 resides in memory during normal operation, Stage 1 fulfills three indispensable systems roles:"""

    content = replace_block(content, stage1_roles_start, stage1_roles_start, new_stage1_roles)
    print("10. Section 4.2 Clustered vs Unclustered Layout sensitivity added.")

    # 11. Section 5.3 Concurrency & Theorem 5
    concur_start = "Aegis serializes state transitions against the storage engine's monotonic watermark $W$"
    thm6_end = "\n\n*Proof.* Let $\\mathtt{trie\\_count}(t) \\le c_{\\text{hist}}^W(t)$ hold prior to an operation"
    new_sec5_concur = """**Concurrency Control, Mutex Serialization, and Atomic CAS**:
To guarantee linearizability without race conditions, Aegis enforces two synchronization layers:
1. *In-Process Commit Lock (`_commit_lock`)*: Within an Aegis instance, Step H (storage commit) and Step I (trie increment) are executed within a mutual exclusion critical section (`with self._commit_lock`). This prevents concurrent writer threads from interleaving watermark advancements with trie mutations.
2. *Storage Atomic Compare-and-Swap (CAS)*: Storage commits in Delta Lake and Apache Iceberg are executed as conditional atomic CAS operations against the table metadata version. If a concurrent external writer commits first, the storage engine rejects the commit with a version conflict. Aegis catches this conflict, fetches the change delta $\Delta D_{W \to W'}$ from the table change data feed, hydrates Stage 1 and Stage 2 under the lock, and re-evaluates the candidate batch (up to 4 retries before spooling).
3. *Multi-Instance Coordination*: In distributed architectures, table partitions are routed to sticky Aegis gate instances (e.g., via Kafka partition keying or Iceberg REST proxy routing). If multiple instances coordinate over shared storage, state hydration from the change data feed is monotonic: each instance applies increments only for committed transactions strictly greater than its current local watermark, guaranteeing idempotency.

**Theorem 5 (Preservation of Invariant I2 Across Arbitrary Process Crashes).** *Under the asymmetric state mutation rule—Increment-After-Commit for admissions and Decrement-Before-Commit for retractions—the in-memory Stage 2 multiplicity $\mathtt{trie\_count}(t)$ satisfies $\mathtt{trie\_count}(t) \le c_{\text{hist}}^W(t)$ across all crash states.*"""

    content = replace_block(content, concur_start, thm6_end, new_sec5_concur)
    print("11. Section 5.3 Concurrency & Theorem 5 updated.")

    # 12. Section 7.1 Dataset setup
    sec7_setup_start = "- **Real-World Empirical Lakehouse Traces"
    sec7_setup_end = "\n- **Controlled Rust Engine Stress Archetypes"
    new_sec7_setup = """- **Real-World Empirical Lakehouse Traces**: Real-world mobility records from NYC TLC Yellow Taxi <sup>[40, 41]</sup> ($N = 2,964,624$ rows, $d = 7$, with $558,450$ distinct equivalence classes across $1,182,962$ trie nodes), clinical inpatient encounters from the Texas Department of State Health Services Public Use Data File <sup>[47]</sup> ($N = 100,000, d = 6..8$) and UCI Diabetes 130-US Hospitals <sup>[39]</sup> ($N = 101,766$ encounters, $d = 6$ quasi-identifiers across 4 cliques with Sweeney/HIPAA DGH generalization), demographic records from UCI Adult Census <sup>[38]</sup> ($N = 32,561, d = 9$), and financial transactions from PaySim <sup>[42]</sup> ($N = 25,000, d = 5..7$).
  *Baseline Ground-Truth Preparation*: Raw clinical and demographic datasets naturally contain high fractions of unique singletons. To establish a compliant baseline state $D_W$ satisfying $k=5$, baseline tables were prepared via standard domain generalization hierarchies (DGH <sup>[2, 3]</sup>)—such as interval binning of age into 5-year bands and truncation of ICD-9 codes to 3-digit chapters—raising non-singleton density from $0.5\%$ to $76.7\%$ (Defect D3)."""

    content = replace_block(content, sec7_setup_start, sec7_setup_end, new_sec7_setup)
    print("12. Section 7.1 Dataset setup updated.")

    # 13. Section 7.3 Throughput demarcation
    sec7_fio_start = "**Comparison Against Full Table Scans (FTS) on Multi-Million-Row Lakehouse Tables**:"
    sec7_fio_end = "\n\n---\n\n### 7.4 RQ3: Multi-Threaded Concurrency Scaling"
    new_sec7_fio = """**Comparison Against Full Table Scans (FTS) and Ingestion Throughput Demarcation**:
On the full 2,964,624-row NYC TLC dataset (80% historical baseline of $2,371,699$ rows across 20 Parquet files, $592,925$ stream candidate rows), a local SSD Full Table Scan reads $7.07\text{ MB}$ of compressed columnar data and requires $3,207.62\text{ ms}$, whereas Aegis reads **$0.00\text{ MB}$** of historical storage during commit evaluation and admits exact ground-truth partitions ($335,809$ compliant records admitted, $257,116$ violations quarantined, $100.0\%$ parity). For standard 1,000-row streaming micro-batches, evaluating the micro-batch in-memory with Aegis requires only $1.63\text{ ms}$, representing a **$1,967\times$ pre-commit streaming blocking latency reduction** compared to stalling the pipeline on an $O(|D_W|)$ full-table scan of $3,207.62\text{ ms}$ over historical storage.
*Evaluation Throughput vs. Serialized Ingestion Throughput*: It is vital to distinguish two operational regimes:
1. *Concurrent Read-Locked Evaluation Throughput*: Under multi-threaded stream evaluation ($\S 7.4$), Aegis achieves **$5.78 \times 10^6\text{ rows/s}$** across 16 threads in Rust for Steps A–F.
2. *End-to-End Serialized Ingestion Throughput*: When admissions include serialized storage commits (Step H), encrypted spooling, audit ledger signing, and persistent disk writes in DuckDB ($\S 7.7$), sustained end-to-end throughput operates at **$9,053\text{--}10,720\text{ rows/s}$**, bounded by persistent disk write sync.
*Timing Floor Setting*: The constant-time response floor $\tau_{\text{floor}}$ ($\S 5.4$) is an optional defense-in-depth against timing side-channels; in our micro-benchmarks, $\tau_{\text{floor}}$ is disabled to report raw execution latency."""

    content = replace_block(content, sec7_fio_start, sec7_fio_end, new_sec7_fio)
    print("13. Section 7.3 Throughput demarcation updated.")

    # 14. Section 7.7 Soak workload reconciliation
    sec7_soak_start = "To evaluate long-horizon memory stability, crash durability (Theorem 6)"
    sec7_soak_end = "\n\n**Table 10: 5,000,000-Row Streaming Soak Progression Telemetry"
    new_sec7_soak = """To evaluate long-horizon memory stability, crash durability (Theorem 5), and emergency spool recovery under sustained streaming load, we executed an extended soak test (`benchmarks/soak_test.py`) against a persistent disk-backed DuckDB table (`soak.duckdb`) on the server host.
*Workload Composition and Reconciliation*:
The soak test evaluated a total of **$50,499$ micro-batches ($5,049,900$ rows)** composed of:
1. **$50,000$ regular stream batches** ($100\text{ rows/batch} = 5,000,000$ rows) committed to storage.
2. **$499$ intermittently injected fault batches** ($100\text{ rows/batch} = 49,900$ rows), injected every 100 batches by mocking storage failure to test fail-closed spooling.
3. **199 simulated process crash restarts** executed every 250 batches (gate teardown and `.aegissnap` reload cycles).
*Evaluation Scope*: The soak test intentionally exercises a bounded 2-QI domain (51 active equivalence classes) under continuous high-frequency admissions to rigorously stress atomic snapshot serialization, crash recovery, and verify zero memory leaks across PyArrow/Rust C-data boundaries under persistent disk churn. High-cardinality scaling (up to 558,450 classes) is independently validated in Sections 7.2–7.6."""

    content = replace_block(content, sec7_soak_start, sec7_soak_end, new_sec7_soak)
    print("14. Section 7.7 Soak workload updated.")

    # 15. Section 7.7 Verification & Parity Snippet
    soak_verify_start = "**Memory Stability and Cold-Start Storage Parity Verification**:"
    soak_verify_end = "\n\n---\n\n### 7.8 RQ7: Production Microservice Stack"
    new_soak_verify = """**Memory Stability and Cold-Start Storage Parity Verification**:
1. *Bounded Steady-State Memory Profile*: As shown in Table 10 and Figure 6, process RSS rose from $275.2\text{ MB}$ to $326.0\text{ MB}$ during the initial 10,000 batches as DuckDB populated its internal buffer pool cache. Across the subsequent **4,000,000 streaming row admissions** (iterations $10,000 \to 50,000$), RSS remained tightly bounded within a $+6.6\%$ span ($324.9\text{ MB}$ minimum to $346.4\text{ MB}$ peak, representing $+6.25\%$ growth relative to the $326.0\text{ MB}$ 10k baseline), confirming zero memory leaks across PyArrow C-data buffers and the Rust engine.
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
proving exact two-sided equivalence class parity (neither overcounting nor undercounting) between the incremental in-memory trie and physical storage after 199 crash restarts."""

    content = replace_block(content, soak_verify_start, soak_verify_end, new_soak_verify)
    print("15. Section 7.7 Verification & Parity snippet updated.")

    # 16. Section 9 Related Work
    related_start = "**Lakehouse Transaction Protocols and Multi-Dimensional Indexing**:"
    related_end = "\n\n---\n\n## 10. Conclusion and Future Work"
    new_related = """**Lakehouse Transaction Protocols and Multi-Dimensional Indexing**:
Delta Lake <sup>[11]</sup>, Apache Iceberg <sup>[12]</sup>, DuckDB <sup>[14]</sup>, and open lakehouse architectures <sup>[45]</sup> rely on per-file min/max zone maps and Z-order space-filling curves <sup>[26, 27]</sup> for query predicate pushdown. Ghinita et al. <sup>[44]</sup> demonstrated space-filling curves for static $k$-anonymity partitioning. While Aoe <sup>[28]</sup>, Yata et al. <sup>[29]</sup>, and Leis et al. (ART <sup>[30]</sup>) developed compact trie indexes for main-memory query processing, Aegis unifies NMI-decomposed spatial void proving (Lemma 2) with a cardinality-ordered adaptive prefix trie and an asymmetric crash-safe watermark commit protocol (Theorem 5) for real-time privacy admission control."""

    content = replace_block(content, related_start, related_end, new_related)
    print("16. Section 9 Related work updated.")

    # 17. Append References [44]-[47]
    new_refs = """\n\n[44] G. Ghinita, P. Kalnis, and M. Kantarcioglu, "Fast space-filling curve based algorithms for $k$-anonymity," in *Proc. ACM SIGMOD International Conference on Management of Data*, Beijing, China, 2007, pp. 279–290.

[45] M. Armbrust, A. Ghodsi, R. Xin, and M. Zaharia, "Lakehouse: A new generation of open data platforms that unify data warehousing and advanced analytics," in *Proc. 11th Conference on Innovative Data Systems Research (CIDR)*, Chaminade, CA, USA, 2021.

[46] C. Dwork, M. Naor, T. Pitassi, and G. N. Rothblum, "Differential privacy under continual observation," in *Proc. 42nd ACM Symposium on Theory of Computing (STOC)*, Cambridge, MA, USA, 2010, pp. 715–724.

[47] Texas Department of State Health Services, "Texas Hospital Inpatient Discharge Public Use Data File (PUDF)," https://www.dshs.texas.gov/center-health-statistics/texas-health-care-information-collection, 2024."""

    if "[44] G. Ghinita" not in content:
        content = content.rstrip() + new_refs
        print("17. References [44]-[47] appended.")

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

    print("ALL 17 REVISIONS APPLIED CLEANLY TO AEGIS_RESEARCH_PAPER.md")

if __name__ == "__main__":
    main()

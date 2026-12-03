#!/usr/bin/env python3
"""Apply comprehensive deep revisions to paper/main.tex."""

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
    path = Path(__file__).resolve().parent / "main.tex"
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # 1. Title and Abstract
    title_start = "\\title{"
    abstract_end = "\\end{abstract}"
    new_title_abstract = """\\title{\\textbf{Zero-I/O Admission Control for Real-Time Lakehouse Privacy:\\\\The Aegis Architecture}}
\\author{
  \\textbf{Pavan Kulkarni}\\\\
  \\href{https://pavankulkarni.com}{pavankulkarni.com} \\quad \\textbar \\quad \\href{https://github.com/pkulkarni245/aegis}{github.com/pkulkarni245/aegis}
}
\\date{October 2026}

\\begin{document}
\\maketitle

\\begin{abstract}
Enterprise analytical data lakehouses built on open table formats such as Apache Iceberg~\\cite{iceberg2024spec} and Delta Lake~\\cite{armbrust2020deltalake} continuously ingest streaming micro-batches into publication-boundary tables that must maintain statutory $k$-anonymity~\\cite{samarati1998protecting,samarati2001protecting,sweeney2002kanonymity} for secondary research, clinical epidemiology, and longitudinal analytics. While initial historical snapshots are scrubbed and audited prior to release, subsequent incremental appends and regulatory record erasures induce \\emph{privacy drift}: arriving low-multiplicity cohorts enter durable storage before reaching threshold $k$ (\\emph{admission drift})---creating an immediate re-identification exposure window---or deletions erode previously compliant equivalence classes below $k$ (\\emph{retraction erosion}). Enforcing $k$-anonymity at stream commit time via full table scans over remote Parquet files incurs $\\mathcal{O}(|D_W|)$ network I/O, violating streaming ingestion latency budgets. Conversely, maintaining flat in-memory exact hash maps yields zero storage I/O at commit time but incurs high memory footprint ($128\\text{--}154\\text{ B/class}$) and requires expensive full-table scans for hierarchical prefix rollups and retraction audits.

In this paper, we first establish four formal impossibility and negative results demonstrating why native lakehouse metadata structures and approximate summaries cannot serve as sound commit-time privacy gates. Specifically, we prove that: (1) sub-linear probabilistic sketches suffer an unavoidable trade-off between semantic inversion (overestimating sketches admit novel singletons, $FN > 0$) and utility collapse (conservative fail-closed summaries have additive error $\\sigma \\approx N/m \\gg k$, rejecting $\\approx 100\\%$ of compliant batches); (2) analytical Fr\\'echet-Hoeffding copula lower bounds~\\cite{sklar1959fonctions,frechet1951tableaux,hoeffding1940masstabinvariante} degenerate identically to zero ($\\mathcal{L} \\equiv 0$) in sparse quasi-identifier spaces where $\\sum_{i=1}^d (1 - P(A_i)) \\ge 1$; (3) 1D Morton (Z-order) bounding intervals~\\cite{morton1966computer} suffer exponential dead-space inflation ($\\rho \\le \\mathcal{O}(N \\cdot 2^{-(B-1)d})$), which Aegis resolves through exact axis-aligned box refinement; and (4) negative spatial bounds soundly prove historical absence ($c_{\\mathrm{hist}}^W(t) = 0$).

To resolve these challenges, we present \\textbf{Aegis}, an inline admission control engine that enforces commit-time $k$-anonymity with zero historical storage reads. Aegis couples a \\textbf{Stage~1 Subspace Morton Void Gate}---which partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \\le 3$) over monotone generalized file bounds $[g(\\min_f), g(\\max_f)]$ with exact Cartesian box refinement---with an authoritative \\textbf{Stage~2 Cardinality-Ordered Adaptive Prefix Trie} (\\texttt{SpatialTrie}). By exploiting prefix sharing across correlated attributes, \\texttt{SpatialTrie} reduces memory consumption by $45.7\\%\\text{--}58.0\\%$ ($35.01\\text{--}64.51\\text{ B/class}$) over flat hash maps, keeping multi-million-row equivalence class spaces resident in CPU cache while enabling $\\mathcal{O}(d)$ hierarchical prefix rollups and retraction audits. The engine is governed by optimistic concurrency control (OCC) watermark verification, an asymmetric crash-safe state transition rule (\\emph{Increment-After-Commit} for admissions, \\emph{Decrement-Before-Commit} for retractions) guaranteeing $\\mathrm{trie\\_count}(t) \\le c_{\\mathrm{hist}}^W(t)$ across arbitrary process crashes, and an AES-256-GCM encrypted snapshot lifecycle paired with isolated durable quarantine and deterministic reconciliation. Evaluated across real and synthetic datasets on a 16-vCPU AMD EPYC server, Aegis constructs baseline indexes in $0.064\\text{--}0.117\\text{ s}$, evaluates 1,000-row micro-batch commits at $1.65\\text{ ms}$ p99 latency with zero historical storage I/O ($1,967\\times$ lower latency than full table scans), scales to $5.78 \\times 10^6\\text{ rows/s}$ across 16 threads, and survives a 5,000,000-row fault-injected streaming soak test across 199 crash restarts and 499 write faults with zero compliance slips, a flat steady-state memory RSS plateau ($6.25\\%$ baseline variance, $+6.6\\%$ peak span), and 100% cold-start index parity.
\\end{abstract}"""

    content = replace_block(content, title_start, abstract_end, new_title_abstract)
    print("1. Title and Abstract updated in main.tex.")

    # 2. Table 2 Update (Taxonomy)
    tab_paradigms_start = "\\begin{table*}[t]\n\\centering\n\\caption{Taxonomy of Candidate Commit-Time Privacy Gating Paradigms}"
    tab_paradigms_end = "\\end{table*}"
    new_tab_paradigms = """\\begin{table*}[t]
\\centering
\\caption{Taxonomy of Candidate Commit-Time Privacy Gating Paradigms}
\\label{tab:paradigms}
\\small
\\begin{tabularx}{\\textwidth}{lcccX}
\\toprule
\\textbf{Enforcement Paradigm} & \\textbf{Commit I/O} & \\textbf{False Negatives ($FN$)} & \\textbf{False Positives ($FP$)} & \\textbf{Primary Trade-Off / Failure Mode in Disaggregated Lakehouses} \\\\
\\midrule
\\textbf{Full Table Scan (\\texttt{GROUP BY})} & $\\mathcal{O}(|D_W|)$ & $0.0\\%$ & $0.0\\%$ & Prohibitive S3/Parquet scan latency ($>3\\text{ s}$ local, minutes on cloud S3) \\\\
\\textbf{1D Manifest Min/Max (MaxEnt)} & $0\\text{ B}$ & $0.0\\%$ & $100.0\\%$ & Ignores cross-column mutual info; overestimates state space by up to $2,697\\times$ \\\\
\\textbf{Bloom / Cuckoo / Count-Min}~\\cite{bloom1970space,fan2014cuckoo,cormode2005countmin} & $0\\text{ B}$ & $>0.0\\%$ (Unsafe) & $0.0\\%$ & One-sided hash collision overestimation admits novel singletons (Theorem~1) \\\\
\\textbf{Fail-Closed Sketches (Misra-Gries / $\\hat{c}-3\\sigma$)} & $0\\text{ B}$ & $0.0\\%$ & $\\approx 100.0\\%$ & Additive error quantum $\\sigma \\approx N/m \\gg k=5$ forces lower bound to 0, destroying utility \\\\
\\textbf{Fr\\'echet-Hoeffding Copulas}~\\cite{sklar1959fonctions,frechet1951tableaux} & $0\\text{ B}$ & $0.0\\%$ & $100.0\\%$ & Lower bound collapses identically to $\\mathcal{L} \\equiv 0$ in sparse spaces (Theorem~2) \\\\
\\textbf{Morton Bounds Alone (No Box Refinement)}~\\cite{morton1966computer} & $0\\text{ B}$ & $94\\%\\text{--}100\\%$ (Unsafe) & $0.0\\%$ & Dead-space inflation $\\rho = \\mathcal{O}(N \\cdot 2^{-(B-1)d})$ permits Cartesian spoofing (Theorem~4) \\\\
\\textbf{Exact In-Memory Hash Map (\\texttt{AHashMap})} & $0\\text{ B}$ & $0.0\\%$ & $0.0\\%$ & High memory footprint ($128\\text{--}154\\text{ B/class}$); $\\mathcal{O}(|U|)$ full scan for prefix rollups and retraction audits \\\\
\\textbf{Aegis Dual-Stage Spatial-Trie} & \\textbf{$0\\text{ B}$} & \\textbf{$0.0\\%$ (Proven)} & \\textbf{$0.0\\%$} & \\textbf{Exact admission safety (Invariant I1) with $45.7\\%\\text{--}58.0\\%$ memory compression ($35.01\\text{--}64.51\\text{ B/class}$) and $\\mathcal{O}(d)$ prefix agility} \\\\
\\bottomrule
\\end{tabularx}
\\end{table*}"""

    content = replace_block(content, tab_paradigms_start, tab_paradigms_end, new_tab_paradigms)
    print("2. Table 2 updated in main.tex.")

    # 3. Contributions in main.tex
    contrib_start = "\\subsection{Contributions}"
    contrib_end = "\\section{Preliminaries, System Model, and Threat Model}"
    new_contrib = """\\subsection{Contributions}
This paper makes four primary contributions:
\\begin{enumerate}
  \\item \\textbf{Formal Impossibility and Negative Results ($\\S 3$)}: We formulate and prove four theorems characterizing the behavior of database metadata structures under $k$-anonymity admission control: \\emph{Sketch Semantic Inversion and Utility Collapse} (Theorem~1), \\emph{Fr\\'echet-Hoeffding Copula Lower-Bound Collapse} (Theorem~2), \\emph{Morton Negative-Space Soundness} (Theorem~3), and \\emph{Morton Dead-Space Inflation} (Theorem~4).
  \\item \\textbf{Dual-Stage Spatial-Trie Index Architecture ($\\S 4$)}: Based on \\emph{Subspace Projection Monotonicity} (Lemma~2), we design a two-stage evaluation engine in Rust. Stage~1 partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \\le 3$) and queries monotone generalized file bounds $[g(\\min_f), g(\\max_f)]$ with exact Cartesian box refinement to prove $c_{\\mathrm{hist}}^W(t) = 0$. Stage~2 maintains exact equivalence-class frequencies in a cardinality-ordered adaptive prefix trie (\\texttt{SpatialTrie}). Compared to exact in-memory hash maps (\\texttt{AHashMap}), \\texttt{SpatialTrie} reduces memory consumption by $45.7\\%\\text{--}58.0\\%$ ($35.01\\text{--}64.51\\text{ B/class}$) and enables $\\mathcal{O}(d)$ hierarchical prefix rollups and retraction audits.
  \\item \\textbf{Crash-Safe Watermark Commit Protocol and Quarantine Lifecycle ($\\S 5$)}: We formalize a correctness model (Invariants I1--I4 under Preconditions PC-1--PC-7) featuring an asymmetric state transition rule (\\emph{Increment-After-Commit} for admissions, \\emph{Decrement-Before-Commit} for deletions) that guarantees $\\mathrm{trie\\_count}(t) \\le c_{\\mathrm{hist}}^W(t)$ across arbitrary process crash states (Theorem~5). We further design an AES-256-GCM encrypted quarantine store, an idempotent background reconciler that promotes delayed cohorts via deterministic content-addressed batch IDs (\\texttt{release-<sha256>}), a SHA-256 hash-chained and Ed25519 digitally signed audit ledger, and active defenses against Sybil cohort stuffing and timing side-channels.
  \\item \\textbf{Multi-Engine Implementation and Empirical Evaluation ($\\S 6\\text{--}\\S 8$)}: To the best of our knowledge, Aegis is the first system to unify spatial void proving, adaptive prefix indexing, and crash-safe watermark commit protocols for lakehouse privacy admission control. We implement Aegis across DuckDB, Delta Lake, Oracle, and an Apache Iceberg REST Catalog proxy. On a 16-vCPU AMD EPYC server, Aegis achieves $0.104\\text{ s}$ index build time on NYC TLC data, $1.65\\text{ ms}$ p99 evaluation latency for 1,000-row batches ($78.8\\times$ lower tail latency than burstable cloud vCPUs), $5.78 \\times 10^6\\text{ rows/s}$ concurrent throughput, and 100% state parity across a 5,000,000-row soak test with 199 crash restarts and 499 injected write faults.
\\end{enumerate}

"""

    content = replace_block(content, contrib_start, contrib_end, new_contrib)
    print("3. Contributions updated in main.tex.")

    # 4. Section 2.1 Scope & Operations
    sec2_scope_start = "\\textbf{Publication Boundary Scope}:"
    sec2_scope_end = "\n\n\\subsection{Subject Multiplicity Models: ENTITY vs. EVENT}"
    new_sec2_scope = """\\textbf{Snapshot Differencing, Operational Workloads, and Publication Boundary Scope}:
Aegis functions as an inline admission gate guaranteeing \\textbf{per-snapshot $k$-anonymity} for every committed table state $D_W$.
\\begin{enumerate}
  \\item \\emph{Lakehouse Operations (\\texttt{UPDATE}, \\texttt{MERGE}, and \\texttt{OPTIMIZE})}: Standard lakehouse operations are fully supported within this transactional model. An \\texttt{UPDATE} or \\texttt{MERGE} operation is evaluated as an atomic composite pair: a retraction of the old tuple representation (Step I Decrement-Before-Commit) followed by an admission evaluation of the updated tuple (Step H Increment-After-Commit). Physical file rewrites (\\texttt{OPTIMIZE}, compaction, or clustering) are idempotent metadata reorganizations: because they preserve row content, they alter file bounding boxes in Stage~1 but leave Stage~2 equivalence-class counts and watermark sequence counters strictly unchanged.
  \\item \\emph{Publication Boundary Scope and Differential Attacks}: If an external adversary possessed continuous, real-time read access to raw lakehouse transaction feeds (e.g., Iceberg commit manifests or Delta CDF logs) at single-micro-batch granularity, computing consecutive differences $\\Delta D_W = D_W \\setminus D_{W-1}$ could isolate admitted cohorts. In production deployments, publication-boundary tables decouple internal real-time streaming admission from external release cadences: while Aegis guarantees that every committed snapshot $D_W$ is $k$-anonymous in its entirety, external secondary researchers query vacuumed, coalesced periodic releases (or query views with release coalescing) rather than observing raw per-micro-batch transaction feeds.
\\end{enumerate}"""

    content = replace_block(content, sec2_scope_start, sec2_scope_end, new_sec2_scope)
    print("4. Section 2.1 Scope updated in main.tex.")

    # 5. Section 2.2 Entity text
    sec2_entity_start = "\\item \\textbf{\\texttt{ENTITY} Subject Model (Default with pseudonymous token)}:"
    sec2_entity_end = "\n  \\begin{equation}\n  c_{\\mathrm{hist}}^W(t) ="
    new_sec2_entity = """\\item \\textbf{\\texttt{ENTITY} Subject Model (Default with pseudonymous token)}: Each row carries a pseudonymous subject key $e(r)$ (hashed internally via XXH3 to a 128-bit identifier, where collision probability across $10^9$ entities is $< 10^{-20}$). Under \\texttt{ENTITY} mode, \\texttt{EntityBookkeeper} tracks $(\\mathrm{entity\\_id}, \\mathrm{leaf\\_id}) \\to \\mathrm{count}$, so memory consumption scales with the number of distinct $(\\mathrm{entity}, \\mathrm{class})$ pairs rather than scalar class counts alone. Historical multiplicity counts distinct entities:"""

    content = replace_block(content, sec2_entity_start, sec2_entity_end, new_sec2_entity)
    print("5. Section 2.2 Entity text updated in main.tex.")

    # 6. Section 2.3 Invariants
    sec2_inv_start = "\\item \\textbf{Invariant I3 (Bounded Erosion Detection)}:"
    sec2_inv_end = "\n\nInvariant I1 holds provably if and only if Preconditions"
    new_sec2_inv = """\\item \\textbf{Invariant I3 (Bounded Erosion Detection)}: Any deletion $\\Delta D^-$ reducing a class below $k$ is deterministically detected and logged to a SHA-256 and Ed25519 audit ledger within a bounded detection interval (synchronously upon \\texttt{retract()} execution, or within a configurable audit window $T_{\\mathrm{audit}}$ during background reconciler passes).
  \\item \\textbf{Invariant I4 (Fail-Closed Operation)}: When evaluation cannot soundly proceed under Preconditions PC-1--PC-7, zero records are committed; batches divert to an encrypted spool.
\\end{itemize}

\\textbf{Retraction Erosion Remediation and False-Positive Semantics}: In clinical trials and healthcare registries, automatically cascade-deleting the remaining $k-1$ innocent rows when one subject retracts consent creates silent data corruption and destroys longitudinal cohort integrity. Instead, Aegis surfaces the tamper-evident audit alert to data stewards, who can selectively re-generalize, suppress, or replenish the cohort via administrative intervention.
\\emph{Precision on False Positives ($FP$)}: In normal steady-state operation under PC-1--PC-7, Aegis guarantees $FP = 0.0\\%$. In the rare event of an ungraceful crash prior to snapshot flush, Theorem~5's asymmetric mutation guarantees undercounting ($\\mathrm{trie\\_count} \\le c_{\\mathrm{hist}}$). This undercount is strictly fail-closed: it may induce temporary, transient false quarantines for borderline classes until the next watermark advance or reconciliation pass restores exact counts, but it strictly prevents false admissions ($FN = 0$)."""

    content = replace_block(content, sec2_inv_start, sec2_inv_end, new_sec2_inv)
    print("6. Section 2.3 Invariants updated in main.tex.")

    # 7. Section 3.2 Theorem 1 formulation
    thm1_start = "\\begin{theorem}[Sketch Incompatibility and Semantic Inversion]"
    thm1_end = "\n\\begin{proof}\nFor any candidate record"
    new_thm1 = """\\begin{theorem}[Sketch Incompatibility, Semantic Inversion, and Utility Collapse]
Let $\\mathcal{S}$ be any sub-linear summary of size $m \\ll |U|$ bits or registers with collision probability $\\epsilon > 0$ or cardinality estimation standard error $\\sigma > 0$. When deployed as an admission gate for incoming batches where local batch multiplicity $c_{\\mathrm{adm}}(t) < k$:
\\begin{enumerate}
  \\item Any unbiased or overestimating estimator (Bloom, Cuckoo, Count-Min, or raw Theta Horvitz-Thompson) incurs a strictly positive probability of compliance false negatives ($P(\\mathrm{FN}_{\\mathrm{gate}}) > 0$), admitting illegal singletons.
  \\item Any strictly underestimating or conservative lower-confidence estimator (Misra-Gries or Theta lower confidence bound $\\hat{c} - z_{\\delta}\\sigma$) avoids false negatives ($FN = 0$) but suffers additive error $\\sigma = \\Omega(N/m) \\gg k$, forcing the lower bound to zero for almost all compliant classes and collapsing utility ($FP \\approx 100\\%$).
\\end{enumerate}
Consequently, any summary capable of sound admission control ($FN = 0$) without utility collapse ($FP < 1$) requires memory scaling with the active support $\\Omega(|U|)$.
\\end{theorem}"""

    content = replace_block(content, thm1_start, thm1_end, new_thm1)
    print("7. Section 3.2 Theorem 1 updated in main.tex.")

    # 8. Section 3.4 Theorem 4 dead space
    thm4_start = "\\begin{theorem}[Morton Dead-Space Inflation and Exponential Density Decay]"
    thm4_end = "\n\n\\section{Dual-Stage Spatial-Trie Index Architecture}"
    new_thm4 = """\\begin{theorem}[Morton Dead-Space Inflation and Exponential Density Decay]
In a $d$-dimensional discretized space $\\Omega_B = \\{0, \\dots, 2^B - 1\\}^d$, let $f$ be a data file of $N$ records whose bounding box spans across the primary dyadic division of the domain (containing at least one tuple $\\mathbf{x}^{(1)} = \\mathbf{0}$ with $Z(\\mathbf{x}^{(1)}) = 0$ and at least one tuple $\\mathbf{x}^{(2)}$ with most significant bit set along dimension $m$, $Z(\\mathbf{x}^{(2)}) \\ge 2^{(B-1)d + (m-1)}$). The 1D Morton bounding interval span satisfies $|I_f| = Z_{\\max}(f) - Z_{\\min}(f) + 1 \\ge 2^{(B-1)d} + 1$, and the density ratio $\\rho$ of occupied points in $f$ to $|I_f|$ decays exponentially with dimension $d$:
\\begin{equation}
\\rho = \\frac{|\\{Z(g(r)) \\mid r \\in f\\}|}{|I_f|} \\le \\frac{N}{2^{(B-1)d} + 1} = \\mathcal{O}\\left(N \\cdot 2^{-(B-1)d}\\right)
\\end{equation}
\\end{theorem}
\\begin{proof}
By bit interleaving, setting the most significant bit ($j = B-1$) of dimension $m \\ge 1$ adds $2^{(B-1)d + (m-1)} \\ge 2^{(B-1)d}$ to the Morton scalar code. Because $\\mathbf{x}^{(2)}$ has its most significant bit set along dimension $m$, $Z_{\\max}(f) \\ge Z(\\mathbf{x}^{(2)}) \\ge 2^{(B-1)d}$. With $\\mathbf{x}^{(1)} = \\mathbf{0}$, $Z_{\\min}(f) = 0$. Therefore, $|I_f| \\ge 2^{(B-1)d} + 1$. Because $f$ contains at most $N$ distinct records, the occupied fraction is bounded by $\\rho \\le \\frac{N}{2^{(B-1)d} + 1} = \\mathcal{O}(N \\cdot 2^{-(B-1)d})$.
\\end{proof}

\\textbf{The Cartesian Spoof Vulnerability and Step 4 Box Refinement}: For $B = 16$ bits and $d = 7$ dimensions, $2^{(B-1)d} = 2^{105} \\approx 4.05 \\times 10^{31}$. As depicted in Figure~\\ref{fig:impossibility}(c), the 1D interval $[Z_{\\min}(f), Z_{\\max}(f)]$ weaves across disconnected empty quadrants of $\\Omega_B$. An adversary can construct a synthetic tuple $x^* = (q_{1,A}, q_{2,B}, \\dots, q_{d,A})$ combining marginal values that appear frequently in separate historical clusters $A$ and $B$ but have never co-occurred ($c_{\\mathrm{hist}}^W(x^*) = 0$). Because $Z(x^*)$ lies numerically between $Z(A)$ and $Z(B)$, a naive 1D interval test alone fails to reject $x^*$, yielding a $94.0\\%\\text{--}100.0\\%$ slip rate.
\\emph{Aegis Resolution}: Aegis eliminates this vulnerability through \\textbf{two-step refinement} ($\\S 4.2$). The Morton interval $[Z(\\mathbf{L}'), Z(\\mathbf{U}')]$ is used strictly as a fast candidate file filter; candidate matches must then pass \\textbf{Step 4 Exact Axis-Aligned Box Refinement}:
\\begin{equation}
\\mathbf{x} \\in \\prod_{i=1}^d [L_{f,i}', U_{f,i}'] \\iff \\forall i \\in \\{1, \\dots, d\\}: L_{f,i}' \\le g_i(\\nu_i(x_i)) \\le U_{f,i}'
\\end{equation}
If $\\mathbf{x}$ falls outside the bounding box for even a single coordinate, it is soundly eliminated. Points falling within overlapping file boxes are then authoritatively verified by Stage~2's exact prefix trie, completely eliminating Cartesian spoof slips ($0.0\\%$ slip rate)."""

    content = replace_block(content, thm4_start, thm4_end, new_thm4)
    print("8. Section 3.4 Theorem 4 updated in main.tex.")

    # 9. Section 4.1 Reclassify Theorem 5 to Lemma 2
    thm5_start = "\\begin{theorem}[Subspace Projection Monotonicity]"
    thm5_end = "\\end{proof}"
    new_thm5 = """\\begin{lemma}[Subspace Projection Monotonicity]
For any $S \\subseteq Q$ and $t \\in \\Omega_Q$, let $\\pi_S(t)$ denote coordinate projection onto $S$. At watermark $W$:
\\begin{equation}
c_{\\mathrm{hist}, Q}^W(t) \\le c_{\\mathrm{hist}, S}^W(\\pi_S(t))
\\end{equation}
Consequently, if $c_{\\mathrm{hist}, S_j}^W(\\pi_{S_j}(t)) = 0$ for any clique $S_j \\in \\mathcal{C}$, then $c_{\\mathrm{hist}, Q}^W(t) \\equiv 0$ strictly.
\\end{lemma}
\\begin{proof}
For table $D_W$, let $M_Q(t) = \\{r \\in D_W \\mid \\pi_Q(g(r)) = t\\}$ and $M_{S_j}(t) = \\{r \\in D_W \\mid \\pi_{S_j}(g(r)) = \\pi_{S_j}(t)\\}$. For every $r \\in M_Q(t)$, equality on all coordinates $q \\in Q$ implies equality on subset $q \\in S_j$, so $r \\in M_{S_j}(t)$. Thus $M_Q(t) \\subseteq M_{S_j}(t)$. Set inclusion preserves cardinality under both \\texttt{EVENT} and \\texttt{ENTITY} models. Multiplicities are non-negative, so a zero on any clique implies $c_{\\mathrm{hist}, Q}^W(t) = 0$.
\\end{proof}"""

    content = replace_block(content, thm5_start, thm5_end, new_thm5)
    print("9. Section 4.1 Lemma 2 updated in main.tex.")

    # 10. Section 4.2 Clustered vs Unclustered Sensitivity
    stage1_roles_start = "\\textbf{Why Stage 1 Remains Essential}:"
    new_stage1_roles = """\\textbf{Empirical Impact of Physical File Layout (Clustered vs. Unclustered Writes)}:
The void-proving effectiveness of Stage~1 depends directly on the tightness of file bounding boxes. In our benchmarks:
\\begin{itemize}
  \\item \\emph{Unclustered / Time-Ordered Ingestion}: When incoming records arrive in arbitrary order, each row group spans wide coordinate intervals ($[\\min, \\max]$ spans almost the full domain). Consequently, bounding boxes overlap heavily, and Stage~1 void proofs drop to $0.0\\%$. In this scenario, Stage~1 safely passes all candidate rows to Stage~2 without false rejections ($FN = 0$).
  \\item \\emph{Clustered / Z-Ordered Ingestion (\\texttt{OPTIMIZE ZORDER})}: When data files are clustered or sorted along quasi-identifier dimensions (standard practice in Delta Lake~\\cite{armbrust2020deltalake} and Iceberg~\\cite{iceberg2024spec}), row-group bounding boxes become tight and disjoint. In this regime, Stage~1 achieves a \\textbf{$100.0\\%$ knockout rate} on out-of-domain and void queries, completely bypassing Stage~2 with zero in-memory trie touches.
\\end{itemize}

\\textbf{Why Stage 1 Remains Essential}:"""

    content = replace_block(content, stage1_roles_start, stage1_roles_start, new_stage1_roles)
    print("10. Section 4.2 Clustered vs Unclustered sensitivity added to main.tex.")

    # 11. Section 5.3 Concurrency & Theorem 5
    concur_start = "\\subsection{Theorem 6: Asymmetric Crash-Safe State Mutation}"
    thm6_end = "\\subsection{Cryptographic Audit Ledger and Active Defenses}"
    new_sec5_concur = """\\subsection{Concurrency Control, Storage CAS, and Theorem 5: Crash-Safe Mutation}
To guarantee linearizability without race conditions, Aegis enforces two synchronization layers:
\\begin{enumerate}
  \\item \\emph{In-Process Commit Lock (\\texttt{\\_commit\\_lock})}: Within an Aegis instance, Step H (storage commit) and Step I (trie increment) are executed within a mutual exclusion critical section. This prevents concurrent writer threads from interleaving watermark advancements with trie mutations.
  \\item \\emph{Storage Atomic Compare-and-Swap (CAS)}: Storage commits in Delta Lake and Apache Iceberg are executed as conditional atomic CAS operations against the table metadata version. If a concurrent external writer commits first, the storage engine rejects the commit with a version conflict. Aegis catches this conflict, fetches the change delta $\\Delta D_{W \\to W'}$ from the table change data feed, hydrates Stage~1 and Stage~2 under the lock, and re-evaluates the candidate batch (up to 4 retries before spooling).
  \\item \\emph{Multi-Instance Coordination}: In distributed architectures, table partitions are routed to sticky Aegis gate instances (e.g., via Kafka partition keying or Iceberg REST proxy routing). If multiple instances coordinate over shared storage, state hydration from the change data feed is monotonic: each instance applies increments only for committed transactions strictly greater than its current local watermark, guaranteeing idempotency.
\\end{enumerate}

\\begin{theorem}[Preservation of Invariant I2 Across Crashes]
Under the asymmetric mutation rule---Increment-After-Commit for admissions and Decrement-Before-Commit for retractions---the in-memory Stage~2 count satisfies $\\mathrm{trie\\_count}(t) \\le c_{\\mathrm{hist}}^W(t)$ across all process crash states.
\\end{theorem}
\\begin{proof}
Let $\\mathrm{trie\\_count}(t) \\le c_{\\mathrm{hist}}^W(t)$ hold prior to mutation:
\\begin{enumerate}
  \\item \\emph{Admissions}: Storage commit ($W \\to W+1$) strictly precedes trie increment. A crash prior to storage commit leaves both states unchanged. A crash after storage commit but before in-memory increment leaves $\\mathrm{trie\\_count}(t) \\le c_{\\mathrm{hist}}^{W+1}(t)$.
  \\item \\emph{Retractions}: The in-memory trie count is decremented and snapshot persisted \\emph{before} the storage deletion commits. A crash prior to storage deletion leaves $\\mathrm{trie\\_count}(t) < c_{\\mathrm{hist}}^W(t)$. Once storage deletion commits, $c_{\\mathrm{hist}}^{W+1}(t) \\ge \\mathrm{trie\\_count}(t)$.
\\end{enumerate}
In all crash interleavings, $\\mathrm{trie\\_count}(t) \\le c_{\\mathrm{hist}}^W(t)$, guaranteeing fail-closed safety (Precondition PC-2).
\\end{proof}

"""

    content = replace_block(content, concur_start, thm6_end, new_sec5_concur)
    print("11. Section 5.3 Concurrency & Theorem 5 updated in main.tex.")

    # 12. Section 7.1 Setup
    sec7_setup_start = "\\subsection{Experimental Setup and Benchmark Methodology}"
    sec7_setup_end = "\n\n\\subsection{RQ1: Validation of Metadata Failure Modes}"
    new_sec7_setup = """\\subsection{Experimental Setup and Benchmark Methodology}
Benchmarks were executed across: (1) a \\textbf{2-vCPU Cloud Host} (AMD EPYC 7B12, 3.83 GiB RAM); and (2) a \\textbf{16-vCPU Dedicated Server} (AMD EPYC 7B13, 62.8 GiB RAM, NVMe SSD). Workloads comprise:
\\begin{itemize}
  \\item \\textbf{Real Lakehouse Traces}: Real mobility records from NYC TLC Yellow Taxi~\\cite{nyctlc2024data,tockar2014riding} ($N = 2,964,624, d = 7, 558,450$ classes), clinical inpatient encounters from Texas Department of State Health Services~\\cite{texas2024inpatient} ($N = 100,000, d = 6..8$) and UCI Diabetes~\\cite{strack2014impact} ($N = 101,766, d = 6$ with Sweeney/HIPAA DGH generalization), demographic records from UCI Adult~\\cite{becker1996adult} ($N = 32,561, d = 9$), and financial transactions from PaySim~\\cite{lopezrojas2016paysim} ($N = 25,000, d = 5..7$).
  \\item \\emph{Baseline Ground-Truth Preparation}: Raw clinical and demographic datasets naturally contain high fractions of unique singletons. To establish a compliant baseline state $D_W$ satisfying $k=5$, baseline tables were prepared via standard domain generalization hierarchies (DGH~\\cite{samarati2001protecting,sweeney2002kanonymity})---such as interval binning of age into 5-year bands and truncation of ICD-9 codes to 3-digit chapters---raising non-singleton density from $0.5\\%$ to $76.7\\%$ (Defect D3).
  \\item \\textbf{Controlled Rust Stress Archetypes}: Generated via \\texttt{benchmarks/run_protocol.py} without generalization to evaluate worst-case unshared trie fanout ($94.8\\%\\text{--}100\\%$ singletons).
\\end{itemize}"""

    content = replace_block(content, sec7_setup_start, sec7_setup_end, new_sec7_setup)
    print("12. Section 7.1 Setup updated in main.tex.")

    # 13. Section 7.7 Soak reconciliation in main.tex
    sec7_soak_start = "\\subsection{RQ6: 5,000,000-Row Soak Evaluation and Durability}"
    sec7_soak_end = "\n\n\\subsection{RQ7: Production Microservice Stack Verification}"
    new_sec7_soak = """\\subsection{RQ6: 5,000,000-Row Soak Evaluation and Durability}
To evaluate long-horizon memory stability, crash durability (Theorem~5), and emergency spool recovery under sustained streaming load, we executed an extended soak test (\\texttt{benchmarks/soak\\_test.py}) against a persistent disk-backed DuckDB table (\\texttt{soak.duckdb}) on the server host.
\\emph{Workload Composition and Reconciliation}:
The soak test evaluated a total of \\textbf{$50,499$ micro-batches ($5,049,900$ rows)} composed of: (1) \\textbf{$50,000$ regular stream batches} ($100\\text{ rows/batch} = 5,000,000$ rows) committed to storage; (2) \\textbf{$499$ intermittently injected fault batches} ($100\\text{ rows/batch} = 49,900$ rows), injected every 100 batches by mocking storage failure to test fail-closed spooling; and (3) \\textbf{199 simulated process crash restarts} executed every 250 batches (gate teardown and \\texttt{.aegissnap} reload cycles).
\\emph{Evaluation Scope}: The soak test intentionally exercises a bounded 2-QI domain (51 active classes) to rigorously stress snapshot serialization, crash recovery, and verify zero memory leaks across PyArrow/Rust C-data boundaries under persistent disk churn. High-cardinality scaling (up to 558,450 classes) is independently validated in Sections~7.2--7.6.

\\begin{figure}[t]
  \\centering
  \\includegraphics[width=\\columnwidth]{figures/fig6_soak_test_stability_and_rss.png}
  \\caption{Extended 50,000-batch (5,000,000-row) streaming soak progression across 199 crash restarts and 499 injected write faults, demonstrating a flat steady-state memory RSS plateau ($6.25\\%$ baseline variance, $+6.6\\%$ peak span) and 100\\% spool recovery.}
  \\label{fig:soak}
\\end{figure}

\\begin{table}[t]
\\centering
\\caption{5,000,000-Row Streaming Soak Telemetry}
\\label{tab:soak}
\\small
\\begin{tabular}{cccccc}
\\toprule
\\textbf{Iter} & \\textbf{Stream Rows} & \\textbf{Crashes} & \\textbf{Faults} & \\textbf{RSS (MB)} & \\textbf{Throughput} \\\\
\\midrule
500 & 50,100 & 2 & 5 & 275.2 & 10,720 r/s \\\\
2,500 & 250,100 & 10 & 25 & 277.0 & 10,686 r/s \\\\
5,000 & 500,100 & 20 & 50 & 306.2 & 10,461 r/s \\\\
10,000 & 1,000,100 & 40 & 100 & 326.0 & 10,265 r/s \\\\
20,000 & 2,000,100 & 80 & 200 & 325.2 & 9,933 r/s \\\\
30,000 & 3,000,100 & 120 & 300 & 334.3 & 9,593 r/s \\\\
40,000 & 4,000,100 & 160 & 400 & 346.3 & 9,277 r/s \\\\
\\textbf{50,000} & \\textbf{5,000,000} & \\textbf{199} & \\textbf{499} & \\textbf{346.4} & \\textbf{9,053 r/s} \\\\
\\bottomrule
\\end{tabular}
\\end{table}

\\textbf{Memory Stability and Storage Parity}:
\\begin{enumerate}
  \\item \\emph{Bounded Steady-State Memory Profile}: Process RSS rose from $275.2\\text{ MB}$ to $326.0\\text{ MB}$ during the initial 10,000 batches as DuckDB populated its buffer cache. Across the subsequent 4,000,000 streaming row admissions, RSS remained tightly bounded within a $+6.6\\%$ span ($324.9\\text{ MB}$ to $346.4\\text{ MB}$, representing $+6.25\\%$ growth relative to the $326.0\\text{ MB}$ 10k baseline), confirming zero memory leaks across PyArrow C-data buffers and the Rust engine.
  \\item \\emph{100\\% Encrypted Spool Recovery}: All 499 injected write fault batches ($49,900$ rows) were captured in \\texttt{.aegisspool}. Running \\texttt{aegis spool drain} decrypted and committed all 499 batches into DuckDB, bringing the physical table to exactly \\textbf{$5,049,900$ rows} ($5,000,000$ regular stream rows + $49,900$ drained spool rows) at final watermark \\texttt{50499}, confirming idempotent drain with zero record duplication.
  \\item \\emph{Bidirectional Cold-Start Index Parity (\\texttt{aegis verify-index})}: Executing clean-slate index verification against the $5,049,900$ rows in \\texttt{soak.duckdb} confirmed \\texttt{\\{"valid": true, "watermark": "50499", "classes\\_checked": 51, "overcounted": [], "undercounted": [], "phantom\\_trie\\_classes": []\\}}, proving exact two-sided equivalence class parity (neither overcounting nor undercounting) between the incremental in-memory trie and physical storage after 199 crash restarts.
\\end{enumerate}"""

    content = replace_block(content, sec7_soak_start, sec7_soak_end, new_sec7_soak)
    print("13. Section 7.7 Soak reconciliation updated in main.tex.")

    # 14. Section 9 Related Work in main.tex
    related_start = "\\section{Related Work}"
    related_end = "\\section{Conclusion and Future Work}"
    new_related = """\\section{Related Work}
\\textbf{Syntactic Anonymity and Static Partitioning}: Samarati and Sweeney introduced $k$-anonymity and generalization hierarchies~\\cite{samarati1998protecting,samarati2001protecting,sweeney2002kanonymity,sweeney2000simple}. Incognito~\\cite{lefevre2005incognito} and Mondrian~\\cite{lefevre2006mondrian} optimized full-domain and kd-tree partitioning. Subsequent work addressed attribute disclosure via $\\ell$-diversity~\\cite{machanavajjhala2007ldiversity} and $t$-closeness~\\cite{li2007tcloseness}, surveyed by Fung et al.~\\cite{fung2010privacy}. Unlike static batch re-publishing, Aegis operates as an incremental, crash-safe admission gate over immutable lakehouse files.

\\textbf{Streaming Privacy-Preserving Data Publishing (PPDP)}: Byun et al.~\\cite{byun2006secure} and Xiao and Tao ($m$-invariance~\\cite{xiao2007minvariance}) studied incremental updates, while Li et al.~\\cite{li2008anonymizing} and Cao et al. (CASTLE~\\cite{cao2011castle}) proposed delay-constrained sliding windows. As shown in Section~5.2, volatile delay windows suffer from crash data loss, heap exhaustion, and timing leaks. Aegis preserves fixed generalization mappings (PC-3) and replaces volatile delay windows with encrypted durable quarantine and background reconciliation.

\\textbf{Differential Privacy and Sketch Analytics}: Differential Privacy~\\cite{dwork2006calibrating,dwork2014algorithmic,dwork2010continual} and SQL DP proxies like Chorus~\\cite{johnson2018towards} add calibrated noise to aggregate query results behind an aggregation barrier. Similarly, HyperLogLog++~\\cite{flajolet2007hyperloglog,heule2013hyperloglog} and Apache DataSketches~\\cite{datasketches2023theta} estimate distinct counts. Aegis addresses the distinct legal and systems regime of row-level microdata publication in disaggregated lakehouses, proving via Theorem~1 why sketches cannot be used without an aggregation barrier.

\\textbf{Lakehouse Transactions and Indexing}: Delta Lake~\\cite{armbrust2020deltalake}, Apache Iceberg~\\cite{iceberg2024spec}, DuckDB~\\cite{raasveldt2019duckdb}, and open lakehouse architectures~\\cite{armbrust2021lakehouse} rely on min/max zone maps and space-filling curves~\\cite{morton1966computer,samet2006foundations} for pruning. Ghinita et al.~\\cite{ghinita2007hilbert} explored space-filling curves for static $k$-anonymity. While compact tries (Aoe~\\cite{aoe1989efficient}, Yata et al.~\\cite{yata2007compact}, ART~\\cite{leis2013art}) have been studied for main-memory processing, Aegis unifies NMI-decomposed spatial void proving (Lemma~2) with an adaptive prefix trie and asymmetric crash-safe commit protocol (Theorem~5) for real-time privacy admission control.

"""

    content = replace_block(content, related_start, related_end, new_related)
    print("14. Section 9 Related work updated in main.tex.")

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)

    print("ALL REVISIONS APPLIED CLEANLY TO main.tex")

if __name__ == "__main__":
    main()

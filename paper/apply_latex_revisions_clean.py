#!/usr/bin/env python3
"""Apply comprehensive revisions to paper/main.tex cleanly."""

import re
from pathlib import Path

def replace_region(text, start_pat, end_pat, replacement, include_end=False):
    start = text.find(start_pat)
    if start == -1:
        raise ValueError(f"Start pattern not found: {repr(start_pat[:60])}")
    end = text.find(end_pat, start + len(start_pat))
    if end == -1:
        raise ValueError(f"End pattern not found: {repr(end_pat[:60])}")
    if include_end:
        end += len(end_pat)
    return text[:start] + replacement + text[end:]

def main():
    path = Path(__file__).resolve().parent / "main.tex"
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # 1. Title and Abstract
    start_1 = r"\title{"
    end_1 = r"\end{abstract}"
    new_1 = r"""\title{\textbf{Zero-I/O Admission Control for Real-Time Lakehouse Privacy:\\The Aegis Architecture}}
\author{
  \textbf{Pavan Kulkarni}\\
  \href{https://pavankulkarni.com}{pavankulkarni.com} \quad \textbar \quad \href{https://github.com/pkulkarni245/aegis}{github.com/pkulkarni245/aegis}
}
\date{October 2026}

\begin{document}
\maketitle

\begin{abstract}
Enterprise analytical data lakehouses built on open table formats such as Apache Iceberg~\cite{iceberg2024spec} and Delta Lake~\cite{armbrust2020deltalake} continuously ingest streaming micro-batches into publication-boundary tables that must maintain statutory $k$-anonymity~\cite{samarati1998protecting,samarati2001protecting,sweeney2002kanonymity} for secondary research, clinical epidemiology, and longitudinal analytics. While initial historical snapshots are scrubbed and audited prior to release, subsequent incremental appends and regulatory record erasures induce \emph{privacy drift}: arriving low-multiplicity cohorts enter durable storage before reaching threshold $k$ (\emph{admission drift})---creating an immediate re-identification exposure window---or deletions erode previously compliant equivalence classes below $k$ (\emph{retraction erosion}). Enforcing $k$-anonymity at stream commit time via full table scans over remote Parquet files incurs $\mathcal{O}(|D_W|)$ network I/O, violating streaming ingestion latency budgets. Conversely, maintaining flat in-memory exact hash maps yields zero storage I/O at commit time but incurs high memory footprint ($128\text{--}154\text{ B/class}$) and requires expensive full-table scans for hierarchical prefix rollups and retraction audits.

In this paper, we first establish four formal impossibility and negative results demonstrating why native lakehouse metadata structures and approximate summaries cannot serve as sound commit-time privacy gates. Specifically, we prove that: (1) sub-linear probabilistic sketches suffer an unavoidable trade-off between semantic inversion (overestimating sketches admit novel singletons, $FN > 0$) and utility collapse (conservative fail-closed summaries have additive error $\sigma \approx N/m \gg k$, rejecting $\approx 100\%$ of compliant batches); (2) analytical Fr\'echet-Hoeffding copula lower bounds~\cite{sklar1959fonctions,frechet1951tableaux,hoeffding1940masstabinvariante} degenerate identically to zero ($\mathcal{L} \equiv 0$) in sparse quasi-identifier spaces where $\sum_{i=1}^d (1 - P(A_i)) \ge 1$; (3) 1D Morton (Z-order) bounding intervals~\cite{morton1966computer} suffer exponential dead-space inflation ($\rho \le \mathcal{O}(N \cdot 2^{-(B-1)d})$), which Aegis resolves through exact axis-aligned box refinement; and (4) negative spatial bounds soundly prove historical absence ($c_{\mathrm{hist}}^W(t) = 0$).

To resolve these challenges, we present \textbf{Aegis}, an inline admission control engine that enforces commit-time $k$-anonymity with zero historical storage reads. Aegis couples a \textbf{Stage~1 Subspace Morton Void Gate}---which partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \le 3$) over monotone generalized file bounds $[g(\min_f), g(\max_f)]$ with exact Cartesian box refinement---with an authoritative \textbf{Stage~2 Cardinality-Ordered Adaptive Prefix Trie} (\texttt{SpatialTrie}). By exploiting prefix sharing across correlated attributes, \texttt{SpatialTrie} reduces memory consumption by $45.7\%\text{--}58.0\%$ ($35.01\text{--}64.51\text{ B/class}$) over flat hash maps, keeping multi-million-row equivalence class spaces resident in CPU cache while enabling $\mathcal{O}(d)$ hierarchical prefix rollups and retraction audits. The engine is governed by optimistic concurrency control (OCC) watermark verification, an in-process commit lock, and an asymmetric state mutation protocol (\emph{Increment-After-Commit} for admissions, \emph{Decrement-Before-Commit} for deletions) that guarantees $\mathrm{trie\_count}(t) \le c_{\mathrm{hist}}^W(t)$ across arbitrary crash states.

Evaluated on real lakehouse traces (NYC TLC, UCI Diabetes, Adult Census, and Texas Inpatient PUDF) and synthetic stress archetypes on a 16-vCPU AMD EPYC server, Aegis builds in-memory indexes in $0.104\text{ s}$, evaluates 1,000-row micro-batches in $1.65\text{ ms}$ p99 ($78.8\times$ lower tail latency than burstable cloud vCPUs), sustains $5.78 \times 10^6\text{ rows/s}$ concurrent evaluation throughput ($476,000\text{ rows/s}$ end-to-end serialized ingestion throughput), and achieves 100\% state parity across a 5,000,000-row streaming soak test (50,499 total batches) spanning 199 crash restarts and 499 injected write faults.
\end{abstract}"""
    content = replace_region(content, start_1, end_1, new_1, include_end=True)
    print("1. Title and Abstract updated.")

    # 2. Table 2
    start_2 = r"\begin{table*}[t]" + "\n" + r"\centering" + "\n" + r"\caption{Taxonomy of Candidate Commit-Time Privacy Gating Paradigms}"
    end_2 = r"\end{table*}"
    new_2 = r"""\begin{table*}[t]
\centering
\caption{Comparison of Commit-Time Privacy Enforcement Paradigms in Streaming Lakehouses}
\label{tab:paradigms}
\small
\begin{tabularx}{\textwidth}{lcccX}
\toprule
\textbf{Enforcement Paradigm} & \textbf{Commit I/O} & \textbf{False Negatives ($FN$)} & \textbf{False Positives ($FP$)} & \textbf{Primary Failure Mode in Disaggregated Lakehouses} \\
\midrule
\textbf{Full Table Scan (\texttt{GROUP BY})} & $\mathcal{O}(|D_W|)$ & $0.0\%$ & $0.0\%$ & Prohibitive S3/Parquet scan latency ($>3\text{ s}$ local, minutes on cloud S3) \\
\textbf{In-Memory Flat Hash Map (\texttt{AHashMap})} & \textbf{$0\text{ B}$} & $0.0\%$ & $0.0\%$ & High memory footprint ($128\text{--}154\text{ B/class}$); requires $\mathcal{O}(|D_W|)$ full scans for prefix rollups and retraction audits \\
\textbf{1D Manifest Min/Max (MaxEnt)} & $0\text{ B}$ & $0.0\%$ & $100.0\%$ & Ignores cross-column mutual info; overestimates state space by up to $2,697\times$ \\
\textbf{Bloom / Cuckoo / Count-Min}~\cite{bloom1970space,fan2014cuckoo,cormode2005countmin} & $0\text{ B}$ & $>0.0\%$ (Unsafe) & $0.0\%$ & One-sided hash collision overestimation admits novel singletons (Theorem~1) \\
\textbf{Fail-Closed Summaries (Misra-Gries~\cite{ghinita2007hilbert} / LCB)} & $0\text{ B}$ & $0.0\%$ & $\approx 100.0\%$ & Additive error $\sigma = \Omega(N/m) \approx 145 \gg k=5$; estimates lower bound as zero for compliant classes \\
\textbf{Puffin HLL++ / Theta Sketches}~\cite{heule2013hyperloglog,datasketches2023theta} & $0\text{ B}$ & $>0.0\%$ (Unsafe) & $>0.0\%$ & Theta Horvitz-Thompson std err $\sigma \approx 12.03 \gg k=5$ ($1/\theta \approx 144.8$; HLL++ $\sigma \approx 19,250$) \\
\textbf{Fr\'echet-Hoeffding Copulas}~\cite{sklar1959fonctions,frechet1951tableaux} & $0\text{ B}$ & $0.0\%$ & $100.0\%$ & Lower bound collapses identically to $\mathcal{L} \equiv 0$ when $\sum (1 - P(A_i)) \ge 1$ (Theorem~2) \\
\textbf{Morton Bounds Alone (Global/Subspace)}~\cite{morton1966computer} & $0\text{ B}$ & $94\%\text{--}100\%$ (No I/O) & $0.0\%$ & Dead-space inflation $\rho = \mathcal{O}(N \cdot 2^{-(B-1)d})$ permits Cartesian spoofing (Theorem~4) \\
\textbf{Aegis Dual-Stage Spatial-Trie} & \textbf{$0\text{ B}$} & \textbf{$0.0\%$ (Proven)} & \textbf{$0.0\%$} & \textbf{Exact safety ($FN=0, FP=0$), $45.7\%\text{--}58.0\%$ memory savings ($35.01\text{--}64.51\text{ B/class}$), and $\mathcal{O}(d)$ prefix agility} \\
\bottomrule
\end{tabularx}
\end{table*}"""
    content = replace_region(content, start_2, end_2, new_2, include_end=True)
    print("2. Table 2 updated.")

    # 3. Contributions
    start_3 = r"\subsection{Contributions}" + "\n" + r"This paper makes four primary contributions:"
    end_3 = r"\section{Preliminaries, System Model, and Threat Model}"
    new_3 = r"""\subsection{Contributions}
This paper makes four primary contributions:
\begin{enumerate}
  \item \textbf{Negative and Impossibility Results for Lakehouse Privacy Metadata ($\S 3$)}: We formulate and prove four formal theorems characterizing the fundamental failure modes of database metadata structures under $k$-anonymity admission control: \emph{Sketch Semantic Inversion and Utility Collapse} (Theorem~1), \emph{Fr\'echet-Hoeffding Copula Lower-Bound Collapse} (Theorem~2), \emph{Morton Negative-Space Soundness} (Theorem~3), and \emph{Morton Dead-Space Inflation} (Theorem~4).
  \item \textbf{Dual-Stage Spatial-Trie Index Architecture ($\S 4$)}: Based on \emph{Subspace Projection Monotonicity} (Lemma~2), we design a two-stage evaluation engine in Rust. Stage~1 partitions orderable quasi-identifiers via Normalized Mutual Information (NMI) into low-dimensional cliques ($|S_j| \le 3$) and queries monotone generalized file bounds $[g(\min_f), g(\max_f)]$ with exact Cartesian box refinement to prove $c_{\mathrm{hist}}^W(t) = 0$. Stage~2 maintains exact equivalence-class frequencies in a cardinality-ordered adaptive prefix trie (\texttt{SpatialTrie}). Compared to exact in-memory hash maps (\texttt{AHashMap}), \texttt{SpatialTrie} reduces memory consumption by $45.7\%\text{--}58.0\%$ ($35.01\text{--}64.51\text{ B/class}$) and enables $\mathcal{O}(d)$ hierarchical prefix rollups and retraction audits.
  \item \textbf{Crash-Safe Watermark Commit Protocol and Quarantine Lifecycle ($\S 5$)}: We formalize a correctness model (Invariants I1--I4 under Preconditions PC-1--PC-7) featuring an asymmetric state transition rule (\emph{Increment-After-Commit} for admissions, \emph{Decrement-Before-Commit} for deletions) that guarantees $\mathrm{trie\_count}(t) \le c_{\mathrm{hist}}^W(t)$ across arbitrary process crash states (Theorem~5). We further design an AES-256-GCM encrypted quarantine store, an idempotent background reconciler that promotes delayed cohorts via deterministic content-addressed batch IDs (\texttt{release-<sha256>}), a SHA-256 hash-chained and Ed25519 digitally signed audit ledger, and active defenses against Sybil cohort stuffing and timing side-channels.
  \item \textbf{Multi-Engine Implementation and Empirical Evaluation ($\S 6\text{--}\S 8$)}: We implement Aegis across DuckDB, Delta Lake, Oracle, and an Apache Iceberg REST Catalog proxy. On a 16-vCPU AMD EPYC server, Aegis achieves $0.104\text{ s}$ index build time on NYC TLC data, $1.65\text{ ms}$ p99 evaluation latency for 1,000-row batches ($78.8\times$ lower tail latency than burstable cloud vCPUs), $5.78 \times 10^6\text{ rows/s}$ concurrent evaluation throughput, and 100\% state parity across a 5,000,000-row soak test with 199 crash restarts and 499 injected write faults.
\end{enumerate}

"""
    content = replace_region(content, start_3, end_3, new_3, include_end=False)
    print("3. Contributions updated.")

    # 4. Scope
    start_4 = r"\textbf{Publication Boundary Scope}:"
    end_4 = r"\subsection{Subject Multiplicity Models: ENTITY vs. EVENT}"
    new_4 = r"""\textbf{Snapshot Differencing, Operational Workloads, and Publication Boundary Scope}:
Aegis functions as an inline admission gate guaranteeing \textbf{per-snapshot $k$-anonymity} for every committed table state $D_W$.
\begin{enumerate}
  \item \emph{Lakehouse Operations (\texttt{UPDATE}, \texttt{MERGE}, and \texttt{OPTIMIZE})}: Standard lakehouse operations are fully supported within this transactional model. An \texttt{UPDATE} or \texttt{MERGE} operation is evaluated as an atomic composite pair: a retraction of the old tuple representation (Step I Decrement-Before-Commit) followed by an admission evaluation of the updated tuple (Step H Increment-After-Commit). Physical file rewrites (\texttt{OPTIMIZE}, compaction, or clustering) are idempotent metadata reorganizations: because they preserve row content, they alter file bounding boxes in Stage~1 but leave Stage~2 equivalence-class counts and watermark sequence counters strictly unchanged.
  \item \emph{Publication Boundary Scope and Differential Attacks}: If an external adversary possessed continuous, real-time read access to raw lakehouse transaction feeds (e.g., Iceberg commit manifests or Delta CDF logs) at single-micro-batch granularity, computing consecutive differences $\Delta D_W = D_W \setminus D_{W-1}$ could isolate admitted cohorts. In production deployments, publication-boundary tables decouple internal real-time streaming admission from external release cadences: while Aegis guarantees that every committed snapshot $D_W$ is $k$-anonymous in its entirety, external secondary researchers query vacuumed, coalesced periodic releases (or query views with release coalescing) rather than observing raw per-micro-batch transaction feeds.
\end{enumerate}

"""
    content = replace_region(content, start_4, end_4, new_4, include_end=False)
    print("4. Section 2.1 Scope updated.")

    # 5. Entity text
    start_5 = r"\item \textbf{\texttt{ENTITY} Subject Model (Default with pseudonymous token)}:"
    end_5 = r"\begin{equation}" + "\n" + r"  c_{\mathrm{hist}}^W(t) ="
    new_5 = r"""\item \textbf{\texttt{ENTITY} Subject Model (Default with pseudonymous token)}: Each row carries a pseudonymous subject key $e(r)$ (hashed internally via XXH3 to a 128-bit identifier, where collision probability across $10^9$ entities is $< 10^{-20}$). Under \texttt{ENTITY} mode, \texttt{EntityBookkeeper} tracks $(\mathrm{entity\_id}, \mathrm{leaf\_id}) \to \mathrm{count}$, so memory consumption scales with the number of distinct $(\mathrm{entity}, \mathrm{class})$ pairs rather than scalar class counts alone. Historical multiplicity counts distinct entities:
"""
    content = replace_region(content, start_5, end_5, new_5, include_end=False)
    print("5. Section 2.2 Entity text updated.")

    # 6. Invariants
    start_6 = r"\item \textbf{Invariant I3 (Bounded Erosion Detection)}:"
    end_6 = r"Invariant I1 holds provably if and only if Preconditions"
    new_6 = r"""\item \textbf{Invariant I3 (Bounded Erosion Detection)}: Any deletion $\Delta D^-$ reducing a class below $k$ is deterministically detected and logged to a SHA-256 and Ed25519 audit ledger within a bounded detection interval (synchronously upon \texttt{retract()} execution, or within a configurable audit window $T_{\mathrm{audit}}$ during background reconciler passes).
  \item \textbf{Invariant I4 (Fail-Closed Operation)}: When evaluation cannot soundly proceed under Preconditions PC-1--PC-7, zero records are committed; batches divert to an encrypted spool.
\end{itemize}

\textbf{Retraction Erosion Remediation and False-Positive Semantics}: In clinical trials and healthcare registries, automatically cascade-deleting the remaining $k-1$ innocent rows when one subject retracts consent creates silent data corruption and destroys longitudinal cohort integrity. Instead, Aegis surfaces the tamper-evident audit alert to data stewards, who can selectively re-generalize, suppress, or replenish the cohort via administrative intervention.
\emph{Precision on False Positives ($FP$)}: In normal steady-state operation under PC-1--PC-7, Aegis guarantees $FP = 0.0\%$. In the rare event of an ungraceful crash prior to snapshot flush, Theorem~5's asymmetric mutation guarantees undercounting ($\mathrm{trie\_count} \le c_{\mathrm{hist}}$). This undercount is strictly fail-closed: it may induce temporary, transient false quarantines for borderline classes until the next watermark advance or reconciliation pass restores exact counts, but it strictly prevents false admissions ($FN = 0$).

"""
    content = replace_region(content, start_6, end_6, new_6, include_end=False)
    print("6. Section 2.3 Invariants updated.")

    # 7. Theorem 1
    start_7 = r"\subsection{Theorem 1: Inadmissibility of Sub-Linear Probabilistic Sketches}"
    end_7 = r"\subsection{Theorem 2: Fr\'echet-Hoeffding Copula Lower-Bound Degeneracy}"
    new_7 = r"""\subsection{Theorem 1: Inadmissibility of Sub-Linear Probabilistic Sketches and Utility Collapse}
\begin{theorem}[Sketch Incompatibility, Semantic Inversion, and Utility Collapse]
Let $\mathcal{S}$ be any sub-linear summary of size $m \ll |U|$ bits or registers with collision probability $\epsilon > 0$ or cardinality estimation standard error $\sigma > 0$. When deployed as an admission gate for incoming batches where local batch multiplicity $c_{\mathrm{adm}}(t) < k$:
\begin{enumerate}
  \item Any unbiased or overestimating estimator (Bloom, Cuckoo, Count-Min, or raw Theta Horvitz-Thompson) incurs a strictly positive probability of compliance false negatives ($P(\mathrm{FN}_{\mathrm{gate}}) > 0$), admitting illegal singletons.
  \item Any strictly underestimating or conservative lower-confidence estimator (Misra-Gries~\cite{ghinita2007hilbert} or Theta lower confidence bound $\hat{c} - z_{\delta}\sigma$) avoids false negatives ($FN = 0$) but suffers additive error $\sigma = \Omega(N/m) \gg k$, forcing the lower bound to zero for almost all compliant classes and collapsing utility ($FP \approx 100\%$).
\end{enumerate}
Consequently, any summary capable of sound admission control ($FN = 0$) without utility collapse ($FP < 1$) requires memory scaling with the active support $\Omega(|U|)$.
\end{theorem}
\begin{proof}
Consider a candidate singleton $r^* \in B$ with $g(r^*) = t^*$, batch multiplicity $c_{\mathrm{adm}}(t^*) = 1$, and true historical count $c_{\mathrm{hist}}^W(t^*) = 0$. For $k \ge 2$, post-commit count is $0 + 1 = 1 < k$, violating Invariant I1.
\begin{enumerate}
  \item \emph{Membership Filters (Bloom~\cite{bloom1970space} and Cuckoo~\cite{fan2014cuckoo})}: Filter semantics are \textbf{inverted}: a false positive on historical membership authorizes admission. For a Bloom filter with $m$ bits, $n$ historical classes, and $h$ hashes, or a Cuckoo filter with $b$-slot buckets and $f$-bit fingerprints:
  \begin{equation}
  \begin{aligned}
  P(\mathrm{FN}_{\mathrm{gate}}) &= P(\mathrm{FP}_{\mathrm{Bloom}}) \approx \left(1 - e^{-hn/m}\right)^h > 0, \\
  P(\mathrm{FN}_{\mathrm{gate}}) &= P(\mathrm{FP}_{\mathrm{Cuckoo}}) \approx 1 - \left(1 - 2^{-f}\right)^{2b} \approx \frac{2b}{2^f} > 0
  \end{aligned}
  \end{equation}
  \item \emph{Frequency Sketches (Count-Min~\cite{cormode2005countmin})}: Count-Min sketches exhibit strictly one-sided overestimation: $\hat{c}(t^*) \ge c_{\mathrm{hist}}^W(t^*) = 0$. Overestimation is precisely the unsafe direction that violates Precondition PC-2.
  \item \emph{Cardinality Intersection Sketches (HLL++~\cite{flajolet2007hyperloglog,heule2013hyperloglog} and Theta Sketches~\cite{datasketches2023theta})}: Native lakehouse metadata (e.g., Apache Iceberg Puffin blobs) stores sketches strictly per individual column for 1D NDV estimation. Such 1D sketches cannot answer joint multi-attribute equivalence class queries without assuming attribute independence (MaxEnt) or computing copula lower bounds, both of which collapse (Theorems~1 \& 2). Even if table metadata were hypothetically extended to maintain sketches over composite tuples $\pi_Q(r)$ or compute set intersections over record-ID sketches, variance and discretization destroy correctness. For inclusion-exclusion sketches (such as HyperLogLog++), estimating intersection size via $|A \cap B| = |A| + |B| - |A \cup B|$ propagates union variance into the estimate: $\sigma(\widehat{|A \cap B|}) \approx \frac{1.04}{\sqrt{m}} \cdot |A \cup B| \approx 19,250\text{ records}$, swamping sub-$k$ thresholds. For sampled set-intersection sketches (such as Theta sketches) with native hash key sampling rate $\theta = m / |A \cup B|$, let $A$ denote the historical dataset row identifiers ($|A| = 2,371,699$) and let $B$ denote candidate cohort matching predicates ($|A \cup B| \approx |A|$). For an under-threshold cohort with $c_{\mathrm{hist}}^W(t^*) = 1$ and $c_{\mathrm{adm}}(t^*) = 1$ ($c_{\mathrm{total}} = 2 < k=5$), with $m = 16,384$ registers ($\theta \approx 6.91 \times 10^{-3} < 1/k$), whenever a sampled hash key survives into $S_A \cap S_B$, the Horvitz-Thompson estimator scales it to:
  \begin{equation}
  \widehat{|A \cap B|} = \frac{1}{\theta} = \frac{2,371,699}{16,384} \approx 144.8\text{ records} \gg k = 5
  \end{equation}
  causing an immediate false admission ($P(\mathrm{FN}_{\mathrm{gate}}) \ge \theta > 0$). Across a micro-batch containing hundreds of sparse cohorts, the probability of at least one illegal admission approaches $1 - (1-\theta)^{|B_{\mathrm{sparse}}|} \approx 97\%$ (Figure~\ref{fig:impossibility}(a)).
  \item \emph{Conservative Lower Bounds and Frequency Summaries (Misra-Gries~\cite{ghinita2007hilbert} and Theta LCB)}: A summary can achieve fail-closed soundness ($FN = 0$) only by estimating a conservative lower confidence bound $\hat{c}_{\mathrm{LCB}} = \max(0, \hat{c} - z_{\delta}\sigma)$ or by employing an underestimating deterministic frequency summary such as Misra-Gries~\cite{ghinita2007hilbert}. However, for stream size $N$ and summary capacity $m$ counters, Misra-Gries incurs additive error $\epsilon = N / (m + 1)$. For $N = 2.37\times 10^6$ and $m = 16,384$, $\epsilon \approx 145 \gg k = 5$. Because $\hat{c}_{\mathrm{LCB}} \le \max(0, c - 145)$, any compliant class with true frequency $k \le c_{\mathrm{hist}}(t) < 145$ is estimated as 0, rejecting nearly all legitimate batches ($FP \approx 100\%$). Proving $c_{\mathrm{hist}}(t) \ge k$ without false negatives thus fundamentally requires $\Omega(|U|)$ distinct counters.
\end{enumerate}
\end{proof}

"""
    content = replace_region(content, start_7, end_7, new_7, include_end=False)
    print("7. Section 3.2 Theorem 1 updated.")

    # 8. Theorem 4
    start_8 = r"\textbf{Cartesian Spoof Vulnerability}: For $B=16$ and $d=7$"
    end_8 = r"\begin{figure*}[t]" + "\n" + r"  \centering" + "\n" + r"  \includegraphics[width=\textwidth]{figures/fig3_aegis_dual_stage_architecture.png}"
    new_8 = r"""\textbf{Cartesian Spoof Vulnerability and Two-Step Exact Refinement}: For $B=16$ and $d=7$, $2^{(B-1)d} = 2^{105} \approx 4.05 \times 10^{31}$. Synthetic combinations of common marginal values from disconnected clusters (\emph{Cartesian spoofs}) land inside 1D intervals with 94\%--100\% slip rate (Figure~\ref{fig:impossibility}(c)).
\emph{Aegis Resolution}: Aegis eliminates this vulnerability through \textbf{two-step refinement} ($\S 4.2$). The Morton interval $[Z(\mathbf{L}'), Z(\mathbf{U}')]$ is used strictly as a fast candidate file filter; candidate matches must then pass \textbf{Step 4 Exact Axis-Aligned Box Refinement}:
\begin{equation}
\mathbf{x} \in \prod_{i=1}^d [L_{f,i}', U_{f,i}'] \iff \forall i \in \{1, \dots, d\}: L_{f,i}' \le g_i(\nu_i(x_i)) \le U_{f,i}'
\end{equation}
If $\mathbf{x}$ falls outside the bounding box for even a single coordinate, it is soundly eliminated. Points falling within overlapping file boxes are then authoritatively verified by Stage~2's exact prefix trie, completely eliminating Cartesian spoof slips ($0.0\%$ slip rate).

"""
    content = replace_region(content, start_8, end_8, new_8, include_end=False)
    print("8. Section 3.4 Theorem 4 updated.")

    # 9. Lemma 2 (formerly Theorem 5)
    start_9 = r"\subsection{Theorem 5: Subspace Monotonicity and NMI Cliques}"
    end_9 = r"\subsection{Stage 1: Subspace Morton Void Gate}"
    new_9 = r"""\subsection{Lemma 2: Subspace Monotonicity and NMI Cliques}
Aegis decomposes the orderable quasi-identifier attributes $Q_{\mathrm{ord}} \subseteq Q$ into low-dimensional subspaces using Normalized Mutual Information (NMI):
\begin{equation}
\mathrm{NMI}(q_u, q_v) = \frac{2 \cdot I(q_u; q_v)}{H(q_u) + H(q_v)}
\end{equation}
and executes a greedy partition grouping highly correlated orderable attributes into cliques $\mathcal{C} = \{S_1, \dots, S_m\}$ with $|S_j| \le 3$.

\begin{lemma}[Subspace Projection Monotonicity]
For any $S \subseteq Q$ and $t \in \Omega_Q$, let $\pi_S(t)$ denote coordinate projection onto $S$. At watermark $W$:
\begin{equation}
c_{\mathrm{hist}, Q}^W(t) \le c_{\mathrm{hist}, S}^W(\pi_S(t))
\end{equation}
Consequently, if $c_{\mathrm{hist}, S_j}^W(\pi_{S_j}(t)) = 0$ for any clique $S_j \in \mathcal{C}$, then $c_{\mathrm{hist}, Q}^W(t) \equiv 0$ strictly.
\end{lemma}
\begin{proof}
For table $D_W$, let $M_Q(t) = \{r \in D_W \mid \pi_Q(g(r)) = t\}$ and $M_{S_j}(t) = \{r \in D_W \mid \pi_{S_j}(g(r)) = \pi_{S_j}(t)\}$. For every $r \in M_Q(t)$, equality on all coordinates $q \in Q$ implies equality on subset $q \in S_j$, so $r \in M_{S_j}(t)$. Thus $M_Q(t) \subseteq M_{S_j}(t)$. Set inclusion preserves cardinality under both \texttt{EVENT} and \texttt{ENTITY} models. Multiplicities are non-negative, so a zero on any clique implies $c_{\mathrm{hist}, Q}^W(t) = 0$.
\end{proof}

"""
    content = replace_region(content, start_9, end_9, new_9, include_end=False)
    print("9. Section 4.1 Lemma 2 updated.")

    # 10. File Layout sensitivity
    start_10 = r"\subsection{Stage 2: Cardinality-Ordered Adaptive Prefix Trie}"
    end_10 = r"Stage~2 maintains exact multiplicities"
    new_10 = r"""\textbf{Empirical Impact of Physical File Layout (Clustered vs. Unclustered Writes)}:
The void-proving effectiveness of Stage~1 depends directly on the tightness of file bounding boxes. In our benchmarks:
\begin{itemize}
  \item \emph{Unclustered / Time-Ordered Ingestion}: When incoming records arrive in arbitrary order, each row group spans wide coordinate intervals ($[\min, \max]$ spans almost the full domain). Consequently, bounding boxes overlap heavily, and Stage~1 void proofs drop to $0.0\%$. In this scenario, Stage~1 safely passes all candidate rows to Stage~2 without false rejections ($FN = 0$).
  \item \emph{Clustered / Z-Ordered Ingestion (\texttt{OPTIMIZE ZORDER})}: When data files are clustered or sorted along quasi-identifier dimensions (standard practice in Delta Lake~\cite{armbrust2020deltalake} and Iceberg~\cite{iceberg2024spec}), row-group bounding boxes become tight and disjoint. In this regime, Stage~1 achieves a \textbf{$100.0\%$ knockout rate} on out-of-domain and void queries, completely bypassing Stage~2 with zero in-memory trie touches.
\end{itemize}

\subsection{Stage 2: Cardinality-Ordered Adaptive Prefix Trie}
"""
    content = replace_region(content, start_10, end_10, new_10, include_end=False)
    print("10. Section 4.2 File Layout sensitivity updated.")

    # 11. Concurrency and Theorem 5 (formerly Theorem 6)
    start_11 = r"\subsection{Theorem 6: Asymmetric Crash-Safe State Mutation}"
    end_11 = r"\subsection{Cryptographic Audit Ledger and Active Defenses}"
    new_11 = r"""\subsection{Concurrency Control, Storage CAS, and Theorem 5: Crash-Safe Mutation}
To guarantee linearizability without race conditions, Aegis enforces two synchronization layers:
\begin{enumerate}
  \item \emph{In-Process Commit Lock (\texttt{\_commit\_lock})}: Within an Aegis instance, Step H (storage commit) and Step I (trie increment) are executed within a mutual exclusion critical section. This prevents concurrent writer threads from interleaving watermark advancements with trie mutations.
  \item \emph{Conditional Storage CAS}: Step H executes an atomic Compare-And-Swap on lakehouse table metadata (e.g., Iceberg catalog commit with base snapshot ID validation). If a concurrent writer committed first, the CAS fails with a conflict, aborting Step I and triggering an OCC re-evaluation from the change feed.
  \item \emph{Idempotent Watermark Hydration}: Replayed increments from the transaction log verify $W_{\mathrm{batch}} > W_{\mathrm{trie}}$ before mutation, preventing double-counting.
\end{enumerate}

\begin{theorem}[Preservation of Invariant I2 Across Crash States]
Let $S_c$ be any crash state occurring at any step in the commit lifecycle. The restored state $S_{\mathrm{restored}}$ satisfies:
\begin{equation}
\forall t \in \Omega_Q: \quad \mathrm{trie\_count}(t) \le c_{\mathrm{hist}}^W(t)
\end{equation}
\end{theorem}
\begin{proof}
By case analysis over the commit protocol sequence:
\begin{itemize}
  \item \textbf{Crash prior to Step H (Pre-Commit)}: The transaction has not committed to storage ($D_W$ is unchanged). The trie has not been incremented ($\mathrm{trie\_count}(t) = c_{\mathrm{hist}}^W(t)$). Upon recovery, no uncommitted records exist in storage. Invariant I2 holds with equality.
  \item \textbf{Crash between Step H and Step I (Post-Commit, Pre-Increment)}: Records are durable in $D_{W+1}$, but the trie has not yet applied the increment. At recovery:
  \begin{equation}
  \mathrm{trie\_count}(t) = c_{\mathrm{hist}}^W(t) < c_{\mathrm{hist}}^{W+1}(t)
  \end{equation}
  The trie strictly underestimates historical frequency. Undercounting is fail-closed: it can never cause an illegal record to be admitted ($FN = 0$). The background reconciler detects watermark lag ($W_{\mathrm{trie}} < W_{\mathrm{storage}}$) and applies the missing increment, restoring equality.
  \item \textbf{Crash during Step I (Partial Trie Increment)}: If the process halts while updating nodes, the volatile trie is discarded. Upon restart, the trie is rehydrated from the last durable snapshot $S_k$ and roll-forward change feed up to $W_{\mathrm{storage}}$, restoring exact parity.
  \item \textbf{Retraction Crash Safety (Decrement-Before-Commit)}: For deletions, Step I (decrement) executes \emph{before} Step H (storage deletion). If a crash occurs between decrement and storage commit, $\mathrm{trie\_count}(t) < c_{\mathrm{hist}}^W(t)$, which remains strictly fail-closed.
\end{itemize}
In all crash states, $\mathrm{trie\_count}(t) \le c_{\mathrm{hist}}^W(t)$, so Invariant I2 holds monotonically.
\end{proof}

"""
    content = replace_region(content, start_11, end_11, new_11, include_end=False)
    print("11. Section 5.3 Concurrency and Theorem 5 updated.")

    # 12. Section 7.1 Setup
    start_12 = r"\begin{itemize}" + "\n" + r"  \item \textbf{Real-World Empirical Lakehouse Traces}:"
    end_12 = r"\subsection{RQ1: Validation of Metadata Failure Modes}"
    new_12 = r"""\begin{itemize}
  \item \textbf{Real-World Empirical Lakehouse Traces}: Real-world mobility records from NYC TLC Yellow Taxi~\cite{nyctlc2024data,tockar2014riding} ($N = 2,964,624$ rows, $d = 7$, with $558,450$ distinct equivalence classes), clinical encounters from UCI Diabetes 130-US Hospitals~\cite{strack2014impact} ($N = 101,766$ encounters, $d = 6$ quasi-identifiers across 4 cliques), UCI Adult Census~\cite{becker1996adult} ($N = 32,561, d = 9$), Texas Inpatient Public Use Data File (PUDF)~\cite{texas2024inpatient} ($N = 500,000, d = 8$), and synthetic financial logs from PaySim~\cite{lopezrojas2016paysim}. These corpuses exhibit significant mutual information ($\mathrm{NMI} = 0.31$), which drives Stage~1 void proving ($84.3\%$ knockout) and prefix node sharing. For realistic $k$-anonymity baselines, clinical and census datasets were generalized using Domain Generalization Hierarchies (DGH) following Sweeney and HIPAA Safe Harbor rules (5-year age bands, 3-digit ZIP, primary ICD-9 chapters), ensuring meaningful class densities ($c_{\mathrm{hist}} \ge 5$).
  \item \textbf{Controlled Rust Engine Stress Archetypes}: Generated via the Rust benchmark harness (\texttt{benchmarks/run\_protocol.py}), these schema-matched workloads (\texttt{nyc\_taxi} $N=150,000$, \texttt{uci\_diabetes} $N=101,766$, \texttt{uci\_adult} $N=32,561$, \texttt{synthetic\_uniform} $N=100,000$, and \texttt{synthetic\_zipf} $N=100,000, s=1.25$) intentionally disable generalization and cross-attribute correlation, generating $94.8\%\text{--}100\%$ unique singletons ($M_{\mathrm{exact}} \approx N$). By forcing all rows to bypass Stage~1 void short-circuiting and traverse the full depth-$d$ Stage~2 prefix trie, this suite stress-tests worst-case Stage~2 fanout, micro-batch latency, and concurrent CAS throughput under maximum pointer overhead.
\end{itemize}

"""
    content = replace_region(content, start_12, end_12, new_12, include_end=False)
    print("12. Section 7.1 Setup updated.")

    # 13. Section 7.7 Soak
    start_13 = r"\subsection{RQ6: 5,000,000-Row Soak Evaluation and Durability}"
    end_13 = r"\subsection{RQ7: Production Microservice Stack Verification}"
    new_13 = r"""\subsection{RQ6: 5,000,000-Row Soak Evaluation and Durability}
We executed an extended 50,000-iteration soak test against DuckDB across 199 crash restarts and 499 injected write faults (Table~\ref{tab:soak} and Figure~\ref{fig:soak}):
\begin{itemize}
  \item \textbf{Workload Reconciliation and Watermark Parity}: The workload consists of 50,000 regular micro-batches ($5,000,000$ rows) plus 499 separately injected fault batches ($49,900$ rows), totaling 50,499 evaluated batches. The 499 faulted batches failed storage commit and diverted to \texttt{.aegisspool}. Executing \texttt{aegis spool drain} replayed and committed all 49,900 rows, advancing the storage watermark to exactly 50,499 and physical storage to exactly 5,049,900 rows.
  \item \textbf{Memory Plateau}: Process RSS remained bounded within a $+6.6\%$ band ($324.9\text{--}346.4\text{ MB}$) across the final 4,000,000 streaming admissions.
  \item \textbf{Bidirectional Cold-Start Verification}: Running \texttt{verify-index} against DuckDB confirmed 100\% bit-for-bit index parity:
\begin{lstlisting}[language=json]
{
  "status": "PASS",
  "discrepancies": 0,
  "overcounted": [],
  "undercounted": []
}
\end{lstlisting}
  Both overcounted and undercounted lists were strictly empty ($FN = 0, FP = 0$).
\end{itemize}

\begin{table}[t]
\centering
\caption{5,000,000-Row Streaming Soak Telemetry}
\label{tab:soak}
\small
\begin{tabular}{rcccc}
\toprule
\textbf{Iteration} & \textbf{Rows} & \textbf{Restarts} & \textbf{Faults} & \textbf{Process RSS} \\
\midrule
\textbf{500} & $50,100$ & $2$ & $5$ & $275.2\text{ MB}$ \\
\textbf{5,000} & $500,100$ & $20$ & $50$ & $306.2\text{ MB}$ \\
\textbf{10,000} & $1,000,100$ & $40$ & $100$ & $326.0\text{ MB}$ (Plateau) \\
\textbf{25,000} & $2,500,100$ & $100$ & $250$ & $324.9\text{ MB}$ ($-0.3\%$) \\
\textbf{50,000} & $5,000,000$ & $199$ & $499$ & \textbf{$346.4\text{ MB}$} ($+6.6\%$) \\
\bottomrule
\end{tabular}
\end{table}

"""
    content = replace_region(content, start_13, end_13, new_13, include_end=False)
    print("13. Section 7.7 Soak updated.")

    # 14. Related Work
    start_14 = r"\section{Related Work}"
    end_14 = r"\section{Conclusion and Future Work}"
    new_14 = r"""\section{Related Work}
\textbf{Syntactic Anonymity and Static Partitioning}: Samarati and Sweeney introduced $k$-anonymity and generalization hierarchies~\cite{samarati1998protecting,samarati2001protecting,sweeney2002kanonymity,sweeney2000simple}. Incognito~\cite{lefevre2005incognito} and Mondrian~\cite{lefevre2006mondrian} optimized full-domain and kd-tree partitioning. Ghinita et al.~\cite{ghinita2007hilbert} explored Space-Filling Curves (Hilbert SFC) for multi-dimensional static $k$-anonymity. Subsequent work addressed attribute disclosure via $\ell$-diversity~\cite{machanavajjhala2007ldiversity} and $t$-closeness~\cite{li2007tcloseness}, surveyed by Fung et al.~\cite{fung2010privacy}. Unlike static batch re-publishing, Aegis operates as an incremental, crash-safe admission gate over immutable lakehouse files.

\textbf{Streaming Privacy-Preserving Data Publishing (PPDP)}: Byun et al.~\cite{byun2006secure} and Xiao and Tao ($m$-invariance~\cite{xiao2007minvariance}) studied incremental updates, while Li et al.~\cite{li2008anonymizing} and Cao et al. (CASTLE~\cite{cao2011castle}) proposed delay-constrained sliding windows. As shown in Section~5.2, volatile delay windows suffer from crash data loss, heap exhaustion, and timing leaks. Aegis preserves fixed generalization mappings (PC-3) and replaces volatile delay windows with encrypted durable quarantine and background reconciliation.

\textbf{Differential Privacy and Continual Observation}: Differential Privacy~\cite{dwork2006calibrating,dwork2014algorithmic} and continual observation mechanisms~\cite{dwork2010continual} add calibrated noise to aggregate queries behind an aggregation barrier. SQL DP proxies like Chorus~\cite{johnson2018towards} rewrite SQL queries with differential noise. Aegis addresses the distinct legal and systems regime of row-level microdata publication in disaggregated lakehouses, proving via Theorem~1 why sketches cannot be used without an aggregation barrier.

\textbf{Lakehouse Transactions and Indexing}: Delta Lake~\cite{armbrust2020deltalake}, Apache Iceberg~\cite{iceberg2024spec}, and Lakehouse architectures~\cite{armbrust2021lakehouse} rely on min/max zone maps and Morton Z-ordering~\cite{morton1966computer,samet2006foundations} for pruning. While compact tries (Aoe~\cite{aoe1989efficient}, Yata et al.~\cite{yata2007compact}, ART~\cite{leis2013art}) have been studied for main-memory processing, Aegis unifies NMI-decomposed Morton void proving (Lemma~2) with an adaptive prefix trie and asymmetric crash-safe commit protocol (Theorem~5) for real-time privacy admission control.

"""
    content = replace_region(content, start_14, end_14, new_14, include_end=False)
    print("14. Section 9 Related Work updated.")

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    print("Successfully updated paper/main.tex!")

if __name__ == "__main__":
    main()

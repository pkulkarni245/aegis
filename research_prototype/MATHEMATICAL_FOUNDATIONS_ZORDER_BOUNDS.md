# Mathematical Foundations of Z-Order Space-Filling Privacy Bounds

This document formalizes the theoretical foundations of pre-commit privacy gating using space-filling curve interval bounds over lakehouse transaction logs.

---

## 1. Problem Formulation and Preliminaries

Let $\mathcal{T}$ be a lakehouse table defined over schema $\mathcal{S} = (\mathcal{Q}, \mathcal{S}_{sens}, \mathcal{A})$, where:
- $\mathcal{Q} = (Q_1, Q_2, \dots, Q_d)$ is an ordered tuple of $d$ quasi-identifier attributes with domains $\mathcal{D}_1, \dots, \mathcal{D}_d$.
- $\mathcal{S}_{sens}$ denotes sensitive payload attributes (e.g., medical diagnosis, salary).
- $\mathcal{A}$ denotes insensitive metadata attributes.

The quasi-identifier space is the Cartesian product:
$$\Omega = \prod_{i=1}^d \mathcal{D}_i$$

Each record $r \in \mathcal{T}$ has a quasi-identifier vector $\mathbf{q}(r) = (q_1, \dots, q_d) \in \Omega$. 

### 1.1 Equivalence Classes and $k$-Anonymity
For any tuple $\mathbf{q} \in \Omega$, the equivalence class count in table $\mathcal{T}$ is:
$$c_{\mathcal{T}}(\mathbf{q}) = |\{ r \in \mathcal{T} \mid \mathbf{q}(r) = \mathbf{q} \}|$$

Table $\mathcal{T}$ satisfies $k$-anonymity if and only if:
$$\forall r \in \mathcal{T}, \quad c_{\mathcal{T}}(\mathbf{q}(r)) \ge K$$

### 1.2 The Lakehouse Incremental Commit Model
Lakehouses (Apache Iceberg, Delta Lake, Apache Hudi) operate on immutable Parquet data files organized into atomic snapshot commits:
$$\mathcal{T}_{new} = \mathcal{T}_{hist} \cup \Delta$$
where $\Delta = \{r_1, \dots, r_m\}$ is an incoming candidate batch contained in staged Parquet files.

**The Privacy Drift Gating Objective:**
Decide whether to accept or reject commit $\Delta$ at the catalog level such that:
$$\forall \mathbf{q} \in \Delta, \quad c_{\mathcal{T}_{new}}(\mathbf{q}) = c_{\mathcal{T}_{hist}}(\mathbf{q}) + c_{\Delta}(\mathbf{q}) \ge K$$
without performing a full scan of historical data files in $\mathcal{T}_{hist}$.

---

## 2. Space-Filling Dimensionality Reduction

To circumvent the curse of dimensionality and the looseness of independent 1D column bounds, we project multi-dimensional quasi-identifiers onto a 1D space-filling curve.

### 2.1 Domain Normalization and Quantization
For each quasi-identifier $Q_i$, we define an order-preserving mapping $\phi_i: \mathcal{D}_i \to \{0, 1, \dots, 2^B - 1\}$, where $B$ is the bit precision per dimension (typically $B = 16$ or $B = 21$ for 64-bit Morton codes with $d \le 4$, or $B = 32$ for 128-bit coordinates):
- Continuous attributes (e.g., age, financial amounts): Min-max affine quantization or empirical quantile binning:
  $$\phi_i(x) = \left\lfloor \frac{x - \min(Q_i)}{\max(Q_i) - \min(Q_i)} \cdot (2^B - 1) \right\rfloor$$
- Discrete categoricals (e.g., race, marital status, ICD-9 prefix): Frequency-sorted lexicographic rank mapping or uniform hashing into $[0, 2^B - 1]$.

### 2.2 Morton (Z-Order) Bit-Interleaving Operator
The Morton projection $Z: \Omega \to \mathbb{Z}^+$ interleaves the binary digits of the normalized coordinates. 
Let $\text{bit}_j(v)$ denote the $j$-th bit of integer $v$ ($0 \le j < B$). The resulting Z-index is:
$$Z(\mathbf{q}) = \sum_{j=0}^{B-1} \sum_{i=1}^d \text{bit}_j(\phi_i(q_i)) \cdot 2^{j \cdot d + (i - 1)}$$

**Theorem 1 (Bijective Spatial Mapping):**
For any discretized grid $\Omega_B = \{0, \dots, 2^B - 1\}^d$, the mapping $Z: \Omega_B \to \{0, \dots, 2^{d \cdot B} - 1\}$ is a bijection.
*Proof:* Each bit of the output index corresponds to exactly one bit of one coordinate axis. The inverse mapping $Z^{-1}(z) = (\phi_1^{-1}, \dots, \phi_d^{-1})$ uniquely reconstructs each coordinate bit $\text{bit}_j(\phi_i) = \text{bit}_{j \cdot d + i - 1}(z)$. Thus, no two distinct spatial points produce the same Z-coordinate. $\blacksquare$

### 2.3 Locality-Preserving Bounds
Let $D_M(x, y) = |Z(x) - Z(y)|$ be the Morton distance, and $D_E(x, y) = \|x - y\|_2$ be Euclidean distance.
The Morton curve satisfies the bounded clustering property:
$$D_E(x, y) \le C_d \cdot (D_M(x, y))^{1/d}$$
where $C_d$ is a dimension-dependent geometric constant. Consequently, records that are close in quasi-identifier space cluster into contiguous numerical ranges on the 1D Z-axis.

---

## 3. The Z-Order Bounding Envelope

A lakehouse table consists of $M$ Parquet data files: $\mathcal{F} = \{F_1, F_2, \dots, F_M\}$. 
Because lakehouses cluster files along partition keys or Z-order curves (e.g., Delta Liquid Clustering, Iceberg Z-ordering), each file $F_j$ spans a localized bounding interval on the Z-axis:
$$\mathcal{I}_j = [Z_{min}(F_j), Z_{max}(F_j)]$$
where $Z_{min}(F_j) = \min_{r \in F_j} Z(\mathbf{q}(r))$ and $Z_{max}(F_j) = \max_{r \in F_j} Z(\mathbf{q}(r))$.

### 3.1 The Safety Invariant ($I_1$)
A file $F_j$ is certified as `is_safe = True` if and only if every equivalence class inside $F_j$ satisfies the local privacy threshold:
$$\forall \mathbf{q} \in F_j, \quad c_{F_j}(\mathbf{q}) \ge K$$
When files are certified, their intervals form the active safe manifest:
$$\mathcal{M}_{safe} = \bigcup_{j: \text{is\_safe}(F_j)} [Z_{min}(F_j), Z_{max}(F_j)]$$

**Lemma 1 (Monotonicity of Safe Intervals):**
Under append-only lakehouse commits, if an interval is certified `is_safe = True` at snapshot $S_t$, it remains safe for all subsequent snapshots $S_{t+k}$:
$$c_{\mathcal{T}_{t+k}}(\mathbf{q}) = c_{\mathcal{T}_t}(\mathbf{q}) + \sum_{i=1}^k c_{\Delta_i}(\mathbf{q}) \ge c_{\mathcal{T}_t}(\mathbf{q}) \ge K$$
*Proof:* Since record deletions are handled by separate compaction/tombstone protocols, incremental record appends satisfy $c_{\Delta}(\mathbf{q}) \ge 0$. The equivalence class size is monotonically non-decreasing. $\blacksquare$

### 3.2 Negative Space Soundness ($I_2$) - Zero False Negatives
The unpopulated coordinate space (the "Void") is the complement of all committed intervals:
$$\mathcal{V} = \mathbb{Z}^+ \setminus \left( \bigcup_{j=1}^M [Z_{min}(F_j), Z_{max}(F_j)] \right)$$

**Theorem 2 (Soundness of Negative Bound):**
If an incoming tuple $\mathbf{q}^*$ maps to coordinate $z^* = Z(\mathbf{q}^*)$ such that $z^* \in \mathcal{V}$, then the historical count is identically zero:
$$c_{\mathcal{T}_{hist}}(\mathbf{q}^*) \equiv 0$$
*Proof:* 
Assume for contradiction that $c_{\mathcal{T}_{hist}}(\mathbf{q}^*) > 0$. 
Then there exists at least one record $r \in \mathcal{T}_{hist}$ such that $\mathbf{q}(r) = \mathbf{q}^*$.
By definition of table partitioning, record $r$ must reside in some committed Parquet file $F_k \in \mathcal{F}$.
By definition of file bounding intervals:
$$Z_{min}(F_k) \le Z(\mathbf{q}(r)) \le Z_{max}(F_k)$$
Since $Z$ is a deterministic function, $Z(\mathbf{q}(r)) = Z(\mathbf{q}^*) = z^*$.
Therefore, $z^* \in [Z_{min}(F_k), Z_{max}(F_k)]$.
This contradicts the premise that $z^* \in \mathcal{V}$, since $\mathcal{V}$ is the disjoint complement of all file intervals. 
Thus, $c_{\mathcal{T}_{hist}}(\mathbf{q}^*) \equiv 0$. $\blacksquare$

**Corollary 2.1 (Deterministic Rejection of Novel Singletons):**
If an incoming candidate batch $\Delta$ contains a tuple $\mathbf{q}^*$ with batch frequency $c_{\Delta}(\mathbf{q}^*) < K$, and $Z(\mathbf{q}^*) \in \mathcal{V}$, the total post-commit frequency satisfies:
$$c_{\mathcal{T}_{new}}(\mathbf{q}^*) = c_{\mathcal{T}_{hist}}(\mathbf{q}^*) + c_{\Delta}(\mathbf{q}^*) = 0 + c_{\Delta}(\mathbf{q}^*) < K$$
The commit causes a privacy drift violation. Rejecting the commit on this condition guarantees **Zero False Negatives ($FN = 0$)** without performing any file scans.

---

## 4. Boundary Ambiguity and Targeted Micro-Scans

When an incoming tuple $z^*$ falls into an interval that is marked `is_safe = False` (or overlaps a boundary where $c_{hist} \in [1, K-1]$), the bounds alone cannot determine if $c_{\mathcal{T}_{hist}}(\mathbf{q}^*) + c_{\Delta}(\mathbf{q}^*) \ge K$.

### 4.1 Surgical Micro-Scan Complexity
Instead of scanning the entire dataset $\mathcal{T}_{hist}$ ($O(N)$ data I/O), the gate identifies the specific file $F_k$ whose interval contains $z^*$.
Because Parquet files maintain dictionary encoding and page indexes (column statistics per page):
1. The interceptor executes a byte-range HTTP GET for the file footer and page index of $F_k$.
2. It evaluates dictionary pages for the target quasi-identifier vector.
3. If the dictionary does not contain the value, count is 0; otherwise, it decodes only the matched page.

**Complexity Bound:**
$$T_{\text{micro-scan}} = O(|F_k|_{\text{page}}) \ll O(N)$$
For a 100 GB lakehouse with 1,000 files of 100 MB each, the micro-scan reads $< 64\text{ KB}$ of dictionary metadata, resolving boundary ambiguity in $< 15\text{ ms}$.

---

## 5. Metadata Complexity and Compaction Bounds

Let $M$ be the number of active Parquet files in the lakehouse snapshot.

### 5.1 Storage Footprint
The `ZBoundManifest` stores a sorted array of disjoint intervals:
$$\mathcal{M} = \{ (Z_{min}^{(1)}, Z_{max}^{(1)}, \text{is\_safe}^{(1)}), \dots, (Z_{min}^{(P)}, Z_{max}^{(P)}, \text{is\_safe}^{(P)}) \}$$
where $P \le M$.

Each interval requires:
- $Z_{min}$: 8 bytes (uint64) or 16 bytes (uint128)
- $Z_{max}$: 8 bytes (uint64) or 16 bytes (uint128)
- Flags & file pointer: 8 bytes
Total per interval $\approx 32$ bytes.

For $M = 10,000$ files:
$$\text{Metadata Size} \approx 320\text{ KB}$$
This payload fits inside an Iceberg Puffin stat blob or Delta Lake `_delta_log` action metadata.

### 5.2 Gating Time Complexity
Given an incoming batch $\Delta$ with $U$ distinct equivalence classes:
1. Local grouping: $O(|\Delta|)$ using hash map.
2. Self-compliance check: $O(U)$.
3. For the remaining $U_{unsatisfied} \le U$ classes:
   - Z-index computation: $O(d)$ bit operations.
   - Binary search in sorted array of $P$ intervals: $O(\log P)$.

**Total Gating Latency:**
$$T_{\text{gate}} = O(|\Delta| + U_{unsatisfied} \cdot (d + \log P))$$
For $|\Delta| = 1,000$ rows, $P = 10,000$ files, $d = 10$:
$$\text{Number of operations} \approx 1,000 + 1,000 \cdot (10 + 14) \approx 25,000\text{ ops}$$
On modern CPU architectures, this executes in **$< 0.8\text{ ms}$**, satisfying lakehouse pre-commit performance requirements.

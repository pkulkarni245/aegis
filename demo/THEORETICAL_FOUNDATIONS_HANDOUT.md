# Privacy Drift Gating in Data Lakehouses
**Reference Notes on Theorems, Derivations, and Algorithm Foundations**

---

## 1. Goal and Problem

When streaming data arrives in micro-batches at a lakehouse (such as Apache Iceberg or Delta Lake), we need to enforce $k$-anonymity ($k \ge 5$) on quasi-identifier columns $Q = \{q_1, \dots, q_d\}$ (such as age, gender, and ZIP code) before committing the new records to storage.

For each incoming record $r$:
- We count how many matching rows already exist in the table ($c_{\text{hist}}$).
- We count how many matching rows arrive in the same micro-batch ($c_{\text{new}}$).
- The total post-commit count is $c_{\text{total}} = c_{\text{hist}} + c_{\text{new}}$.

The decision rule is straightforward:
- **Safe (Admit):** If $c_{\text{total}} \ge 5$, the record belongs to a group of at least 5 people. It is safe to write to disk.
- **Unsafe (Block or Quarantine):** If $c_{\text{total}} < 5$ and $c_{\text{hist}} = 0$, this record introduces a brand new singleton that has never been seen before. Writing it to disk exposes an individual. It must be blocked or held in quarantine.

### Why Scanning the Table is Too Slow
To calculate $c_{\text{hist}}$ exactly, the database must query Parquet files stored remotely on S3 or cloud storage. On our 2.37-million row test dataset, this full scan takes about **24 ms per batch**. When micro-batches arrive every 10 to 50 ms, the system falls behind and cannot keep up with incoming data.

### Why Standard Approximations Cannot Be Used
We cannot simply replace disk scans with standard probabilistic sketches or database approximations. In privacy compliance, admitting an unprotected individual ($c_{\text{total}} < 5$) permanently writes identifiable data to cloud storage. 

This creates a strict requirement: **zero false negatives ($FN = 0$)**. The gate is allowed to flag an ambiguous record for secondary inspection, but it must **never** mistakenly classify an unmasked singleton as safe.

---

## 2. Summary of Theorems

The table below summarizes what each theorem proves about why naive data structures fail and why our hybrid approach works.

| Theorem | Method Tested | Formula / Bound | What Happens in Practice | Real-World System Context |
| :--- | :--- | :--- | :--- | :--- |
| **Theorem 1** | **Bloom, HLL++ & Theta Sketches**<br>*(Probabilistic Sketches)* | $$P(\text{FP})_{\text{Bloom}} \approx \left(1 - e^{-k'n/m}\right)^{k'} > 0$$$$\text{RSE}_{\text{HLL}} = \frac{\sigma}{N} \approx \frac{1.04}{\sqrt{m}} \implies \sigma \approx 19,270\text{ rows}$$ | **Privacy Leaks ($FN > 0$):** A Bloom filter false positive mistakenly reports that a new singleton already existed ($c_{\text{hist}} \ge 5$), letting it leak to disk. For HLL++, cardinality noise ($\sigma \approx 19,270\text{ rows}$, min step $\Delta \approx 100$) drowns out the $k=5$ threshold. For Theta sketches, a single collision scales by $1/\theta \approx 579\text{ rows}$. | Used in **Delta Lake** (Bloom index), **Apache Iceberg** (Puffin Bloom & Theta sketches), **Apache Druid / Pinot** (Theta sketches), **Google BigQuery** (HLL++), and **Databricks / Spark** (`approx_count_distinct`). Cannot be repurposed for privacy admission. |
| **Theorem 2** | **Copula Lower Bounds**<br>*(Database Query Planners)* | $$\mathcal{L} = \max\left(0, 1 - \sum_{i=1}^d (1 - P(A_i))\right) \equiv 0$$$$\iff \sum_{i=1}^d (1 - P(A_i)) \ge 1$$ | **100% False Rejection:** Databases use this formula to estimate multi-column selectivity from 1D stats. On columns with many values (like ZIP codes), the lower bound drops to exactly 0 every time, rejecting all valid batches. | Used in **PostgreSQL** and **Spark Catalyst** optimizers for multi-column selectivity. Fails on high-cardinality quasi-IDs. |
| **Theorem 3** | **Morton Curve Void Gaps**<br>*(1D Space-Filling Curves)* | $$z(\pi_Q(r)) \notin \bigcup_{f \in \mathcal{F}} [z_{\min}(f), z_{\max}(f)] \implies c_{\text{hist}}(\pi_Q(r)) \equiv 0$$ | **Fast Outlier Pruning:** Z-order curves turn multiple columns into a 1D line. If a new row lands in a gap where no files exist, we know with 100% certainty that the count is 0, using only file metadata and **0 bytes of disk reads**. | Used in **Delta Lake** (`ZORDER BY`) and **Apache Iceberg** file layout metadata ($[z_{\min}, z_{\max}]$). |
| **Theorem 4** | **Dead Space & Cartesian Spoofs**<br>*(Higher Dimensions)* | $$\rho = \frac{N}{\|I\|} \le \frac{N}{2^{(B-1)d}} = \mathcal{O}(2^{-Bd}) \to 0$$$$(d \ge 4 \implies \text{dead space} > 99.999\%)$$ | **False File Overlaps:** In 4 or more dimensions, 1D file intervals enclose over 99.999% empty space. A combination that never actually existed can still fall inside a file's range, tricking the system into scanning S3 anyway. | Exposes the limit of 1D space-filling curve indexes in modern high-dimensional lakehouse tables. |
| **Theorem 5** | **Subspace Projection & Prefix Trie**<br>*(Our Hybrid Approach)* | $$\forall S \subseteq Q, \quad c_{\text{hist}, Q}(t) \le c_{\text{hist}, S}(\pi_S(t))$$$$c_{\text{hist}, S}(\pi_S(t)) = 0 \implies c_{\text{hist}, Q}(t) \equiv 0$$ | **Exact Gating in 0.42 ms:** If a record doesn't exist in a small subset of columns, it cannot exist in the full table. We filter outliers on small 2D/3D spaces first, then check remaining candidates in an in-memory prefix trie in $O(d)$ time. | Adapts **DuckDB's Adaptive Radix Tree (ART)** architecture to front-run lakehouse storage engines. |

---

## 3. Mathematical Proofs and Explanations

### Theorem 1: Why Probabilistic Sketches Fail (Exact Derivations, Units, and Cardinality Scaling)

#### 1. HyperLogLog++ Standard Deviation, Physical Units, and Table Cardinality Dependence
How does HyperLogLog estimation error actually work, what are its units, and how does it depend on table size?

1. **Physical Units and Parameters:**
   - Historical lakehouse cardinality: $N = |A| = 2,371,699 \text{ records}$ (units: $[\text{records}]$).
   - Candidate record arriving in stream: $|B| = 1 \text{ record}$ (units: $[\text{records}]$).
   - Standard register precision: $p = 14 \implies m = 2^{14} = 16,384 \text{ registers}$ (dimensionless count of memory buckets). This is the default precision used by Google BigQuery, Databricks Runtime, Apache Spark, and Redis.

2. **The Dimensionless Relative Error (Flajolet et al. 2007):**
   In HyperLogLog, the fundamental theoretical bound is the **Relative Standard Error (RSE)**:
   $$\text{RSE} = \frac{\sigma(\hat{N})}{N} \approx \frac{\beta_m}{\sqrt{m}} \approx \frac{1.04}{\sqrt{m}}$$
   Notice that RSE is **dimensionless** (a percentage). For $m = 16,384$ registers:
   $$\text{RSE} = \frac{1.04}{\sqrt{16,384}} = \frac{1.04}{128} \approx 0.008125 \quad (0.8125\%)$$

3. **Absolute Standard Deviation Directly Depends on Table Cardinality $N$:**
   The absolute standard deviation $\sigma$ has units of **records** ($[\text{records}]$) and scales directly and linearly with the table cardinality $N$:
   $$\sigma(\hat{N}) = N \times \text{RSE} = N \times \frac{1.04}{\sqrt{m}} \quad [\text{records}]$$
   Plugging in our table cardinality $N = 2,371,699 \text{ records}$:
   $$\sigma(\hat{N}) = 2,371,699 \text{ records} \times 0.008125 \approx \mathbf{19,270 \text{ records}}$$
   On a table of 2.37 million records, an HLL++ cardinality estimate naturally fluctuates by **$\pm 19,270$ records**!

4. **Inclusion-Exclusion Intersection Variance Catastrophe:**
   HLL cannot inspect elements directly; it only stores register maximums. To estimate how many times a candidate record appears in the table ($|A \cap B|$), it must compute:
   $$\widehat{|A \cap B|} = \hat{N}_A + \hat{N}_B - \widehat{|A \cup B|}$$
   Because $\hat{N}_A$ and $\widehat{|A \cup B|}$ are both estimates of sets of size $\approx 2.37 \text{M}$ records, their variance compounds:
   $$\text{Var}(\widehat{|A \cap B|}) \approx \text{Var}(\hat{N}_A) + \text{Var}(\widehat{|A \cup B|}) \approx 2 \times (19,270 \text{ records})^2 \approx 7.43 \times 10^8 \text{ records}^2$$
   $$\sigma_{\cap} \approx \sqrt{2} \times 19,270 \text{ records} \approx \mathbf{27,250 \text{ records}}$$

5. **The Discrete Single-Register Jump ($\Delta \hat{N}$):**
   Even if the two sketches share historical registers, what happens when a single record $b$ updates the sketch?
   Record $b$ hashes into one register $j$. If its leading zeros exceed the existing value, register $M_j$ increments by 1.
   From the HLL harmonic mean formula $\hat{N} = \frac{\alpha_m m^2}{\sum 2^{-M_i}}$, incrementing one register shifts the total estimate by:
   $$\Delta \hat{N} \approx \frac{N}{2 \alpha_m m} = \frac{2,371,699 \text{ records}}{2 \times 0.7213 \times 16,384} \approx \mathbf{100.3 \text{ records}}$$
   The smallest non-zero jump an HLL sketch can register is **$\approx 100$ records**. (With 16 registers as shown in the visual slide, this jump is over $110,000$ records!).

6. **Clarification on the Visual Slide Parameter ($\sigma \approx 12$):**
   In the presentation demo on Slide 3B, an illustrative Gaussian curve was rendered on an HTML canvas ($650\text{px}$ wide) to visually explain why overlapping distributions prevent distinguishing $c = 0$ from $c = 5$. To fit on screen, the graphic designer originally used an illustrative scale factor of 12.
   In reality, the true mathematical noise is **$\sigma \approx 19,270 \text{ records}$** (and the minimum discrete jump is **$\Delta \approx 100 \text{ records}$**). The real noise is thousands of times worse than the visual mockup! With a standard error of $\pm 19,270$ records, the compliance threshold $k=5$ is only $0.00025\sigma$ — it is completely drowned in noise. HyperLogLog is mathematically incapable of record-level $k=5$ admission gating.

#### 2. What about Apache DataSketches (Theta Sketches) in Iceberg Puffin Files and Apache Druid?
Why couldn't we use Theta Sketches instead of HLL++, since Theta sketches are specifically designed for set intersections ($A \cap B$)?
- **How Theta Sketches Work:** A Theta sketch maintains a sample of hashes that fall below a dynamic threshold $\theta \in (0, 1]$. To intersect table $A$ ($N = 2,371,699$) with an incoming record $B$ ($|B| = 1$), the engine retains items whose hashes appear in both sketches and are $< \min(\theta_A, \theta_B)$.
- **The Sampling Threshold Collapse:** For our table of $N = 2,371,699$ rows with default sketch size $k_{\text{sketch}} = 4,096$, the historical sampling rate is:
  $$\theta_A \approx \frac{k_{\text{sketch}}}{N} = \frac{4,096}{2,371,699} \approx 0.001726$$
- **The Intersection Estimator:**
  $$\widehat{|A \cap B|} = \frac{|S_A \cap S_B|}{\min(\theta_A, \theta_B)}$$
- **Why this Fails on Asymmetric Cardinalities ($|A| \gg |B|$):**
  If incoming candidate $b$ is sampled into the sketch and triggers a single hash match with any historical entry, the estimate does *not* increase by 1. Instead, it multiplies by the inverse sampling threshold $\frac{1}{\theta_A}$:
  $$\Delta = \frac{1}{\theta_A} \approx \frac{2,371,699}{4,096} \approx \mathbf{579 \text{ records!}}$$
  A single false collision produces an instantaneous estimated count of **579 records**, obliterating our $k=5$ threshold by over two orders of magnitude! Thus, Theta sketches suffer from catastrophic discretization error when intersecting a single record with a multi-million-row lakehouse table.

#### 3. The Bloom Filter Inversion
A Bloom filter guarantees zero false negatives for set membership ($x \in S \implies \text{query}(x) = \text{true}$). However, privacy gating requires verifying that a candidate is *not* in the set ($c_{\text{hist}} = 0$). When the filter produces a false positive ($\text{query}(x) = \text{true}$ when $x \notin S$), the gate assumes the candidate belongs to an existing group and lets it through. Therefore:
$$\text{Filter False Positive } (FP_{\text{filter}} > 0) \implies \text{Compliance False Negative } (FN_{\text{compliance}} > 0)$$

#### 4. Why Google Analytics 4 (GA4) Can Use HLL++
GA4 uses HLL++ behind an aggregation barrier to display summary charts on dashboards (such as daily active users). A small estimation error on a dashboard only changes a high-level chart number. In our lakehouse setting, an error writes an identifiable person's raw record directly to cloud storage.

---

### Theorem 2: Fréchet-Hoeffding Copula Lower Bound Zero-Collapse
- Database query optimizers estimate multi-column selectivity using the Fréchet-Hoeffding lower copula bound:
  $$\mathcal{L} = \max\left(0, \sum_{i=1}^d P(A_i) - (d - 1)\right)$$
- Let $\delta_i = 1 - P(A_i)$ be the deficit (the probability that column $i$ does not match). Then:
  $$\sum_{i=1}^d P(A_i) - (d-1) = \sum_{i=1}^d (1 - \delta_i) - d + 1 = 1 - \sum_{i=1}^d \delta_i$$
  Therefore, $\mathcal{L} \equiv 0 \iff \sum_{i=1}^d (1 - P(A_i)) \ge 1$.
- Columns with many distinct values (like 5-digit ZIP codes with $P < 0.001$, and birth dates with $P < 0.003$) have deficits close to 1: $\delta_1 = 0.999$ and $\delta_2 = 0.997$. Their sum is $1.996 \ge 1$.
- For any realistic combination of 2 or more quasi-identifiers, the formula drops to 0. Relying on this formula causes the system to estimate $c_{\text{hist}} = 0$ for every incoming row, rejecting 100% of all valid batches.

---

### Theorem 3: Morton Curve Void Gaps
- Let $\mathcal{F}$ be the set of $M$ Parquet data files. The Morton encoding $z: \mathbb{R}^d \to \mathbb{Z}^+$ interleaves the bits of all coordinates, ordering multi-dimensional points along a 1D line. Each file $f$ records its 1D range $I_f = [z_{\min}(f), z_{\max}(f)]$ in table metadata.
- Because the mapping is deterministic, every record in file $f$ maps to a value inside $I_f$. Therefore:
  $$z(\pi_Q(t)) \notin \bigcup_{f \in \mathcal{F}} I_f \implies \forall f \in \mathcal{F}, \quad t \notin f \implies c_{\text{hist}}(\pi_Q(t)) \equiv 0$$
- If an incoming row lands in a gap between file intervals, we can verify that its historical count is 0 using a simple binary search on metadata, without reading any Parquet files from S3.

---

### Theorem 4: Dead Space Inflation and Cartesian Spoofs
- In $d$-dimensional space where each column uses $B$ bits, total coordinate space has $2^{Bd}$ cells.
- If a file contains two records that differ in their most significant bit along dimension 1 ($x_1^{(1)} = 0, x_1^{(2)} = 2^{B-1}$), the 1D interval between them spans:
  $$\Delta z = z(\mathbf{x}^{(2)}) - z(\mathbf{x}^{(1)}) \ge 2^{(B-1)d}$$
- For a file containing $N$ actual records, the density of real points inside this 1D range is:
  $$\rho = \frac{N}{|I|} \le \frac{N}{2^{(B-1)d}} = \mathcal{O}(2^{-Bd}) \to 0$$
- For 7 columns with 16 bits each, the space has $2^{112} \approx 5 \times 10^{33}$ cells. Even 100,000 real records cover less than $10^{-28}$ of that volume. Over 99.999% of the 1D interval is empty dead space.
- An unseen combination of values (a "Cartesian spoof") can easily land inside a file's 1D interval even though no matching record exists in that file. This triggers a false alarm and forces an expensive S3 scan.

---

### Theorem 5: Subspace Monotonicity and In-Memory Prefix Trie
- For any subset of columns $S \subseteq Q$:
  $$\pi_S(r) = \pi_S(t) \impliedby \pi_Q(r) = \pi_Q(t) \implies c_{\text{hist}, Q}(t) \le c_{\text{hist}, S}(\pi_S(t))$$
  Contrapositive: If a record has count 0 on a subset of columns, its count on the full set of columns must also be 0.
- **How the Hybrid Gate Works:**
  1. **Stage 1 (Low-D Spatial Gate):** We group columns into small correlated sets of 2 or 3 attributes using Normalized Mutual Information. Outliers that fall outside these small ranges are dropped immediately via Theorem 3 ($O(1)$ time, 0 disk reads).
  2. **Stage 2 (In-Memory Prefix Trie):** Records that pass Stage 1 are checked against an in-memory prefix trie storing all observed combinations. Checking the trie takes exactly $d$ pointer hops ($O(d)$ time), completely independent of how many millions of rows are in the table.

---

## 4. Benchmark Results on 2.37-Million Row Dataset

| Method | Check Time | False Negatives ($FN$) | False Positives ($FP$) | Parquet Disk Reads | Memory Used | Practical Result |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Full Table Scan (Baseline)** | $24.2\text{ ms}$ ($O(N)$) | $0.00\%$ (Exact) | $0.00\%$ | $3.80\text{ MB}$ / batch | Negligible | **Too slow:** Bottlenecks streaming ingest |
| **Bloom Filters** | $0.08\text{ ms}$ ($O(k')$) | **$> 0.00\%$ (Fatal)** | $0.00\%$ | $0.00\text{ MB}$ | $1.2\text{ MB}$ | **Unusable:** Leaks singletons to storage |
| **HyperLogLog++** | $0.15\text{ ms}$ ($O(m)$) | **Catastrophic ($\sigma \approx 19,270\text{ rows}$)** | High | $0.00\text{ MB}$ | $0.8\text{ MB}$ | **Unusable:** Noise drowns $k=5$ threshold |
| **Copula Lower Bound** | $0.02\text{ ms}$ ($O(d)$) | $0.00\%$ | **$100.0\%$ (All)** | $0.00\text{ MB}$ | Negligible | **Unusable:** Rejects 100% of all valid batches |
| **1D Morton (Z-Order alone)** | $0.11\text{ ms}$ ($O(\log M)$) | $0.00\%$ | High (Dead Space) | $0\text{ MB}$ (Void) / $3.8\text{ MB}$ (Spoof) | $0.4\text{ MB}$ | **Partial:** Tricked by empty dead space |
| **Hybrid Spatial-Trie (Ours)** | **$0.42\text{ ms}$ ($O(d)$)** | **$0.00\%$ (Exact)** | **$0.00\%$ (Exact)** | **$0.00\text{ MB}$ (Zero)** | **$3.2\text{ MB}$** | **Production-Ready: 57x faster than baseline** |

---

## Technical Appendices: How Each Technology Works (Intuition, System Context & Mechanics)

### Appendix A: Bloom Filters

#### 1. Conceptual Mental Model (The Light Bulb Analogy)
Imagine a nightclub with a guest list of 10 million people. The bouncer cannot carry a physical notebook with 10 million names. 
Instead, the wall has a row of light bulbs, all initially turned OFF.
- Whenever someone is added to the guest list, you roll 3 dice (hash functions) based on their name to get 3 bulb numbers (say #14, #82, and #305), and you flip those 3 switches ON.
- When a guest arrives at the door, the bouncer rolls the dice for their name and checks those 3 bulbs.
- **Definite "No":** If even *one* of those 3 bulbs is OFF, that person was 100% never on the list.
- **The Catch (False Positives):** What if three completely different people earlier turned on bulb #4, bulb #11, and bulb #22? For example: Patient 1 (John: `Age 88`) turns on bulb #4, Patient 2 (Alice: `ZIP 02138`) turns on bulb #11, and Patient 3 (Bob: `Hours 99`) turns on bulb #22. A new candidate arrives—**Margaret Holden** with the combination `[Age 88, ZIP 02138, Hours 99]`. Her three hashes land on bulbs 4, 11, and 22! Because all three bulbs are already ON, the bouncer mistakenly thinks "Welcome back!", even though NO ONE with her exact combination ever existed before.

```
[Patient 1: John (Age 88, ZIP 02134, 40 hrs)]   ---> [h1(Age 88)]    ---> Bulb #4:  [ON]
[Patient 2: Alice (Age 35, ZIP 02138, 35 hrs)]  ---> [h2(ZIP 02138)] ---> Bulb #11: [ON]
[Patient 3: Bob (Age 50, ZIP 90210, 99 hrs)]    ---> [h3(Hours 99)]  ---> Bulb #22: [ON]

[Margaret Holden: (Age 88, ZIP 02138, Hours 99)]
               ---> [h1(Age 88)]    ---> Bulb #4:  (already ON from Patient 1)
               ---> [h2(ZIP 02138)] ---> Bulb #11: (already ON from Patient 2)
               ---> [h3(Hours 99)]  ---> Bulb #22: (already ON from Patient 3)
               ===> ALL 3 BULBS ON! Filter admits Margaret! (False Positive Collision -> FN > 0)
```

#### 2. Where It Is Used in Real Database & Lakehouse Systems
- **Delta Lake:** Delta Lake allows creating Bloom filter indexes (`CREATE BLOOMFILTER INDEX ON TABLE ...`) on high-cardinality columns (e.g. `user_id`, `uuid`). When a user runs a query with a filter, Delta checks the Bloom filter to skip Parquet files that definitely do not contain the target key.
- **Apache Iceberg:** Iceberg writes Bloom filters into **Puffin metadata files** and Parquet file footers to allow query engines to prune files without reading columnar data pages.
- **Apache Spark:** Spark's query optimizer injects runtime Bloom filters for Dynamic Partition Pruning (DPP) and Broadcast Hash Joins, filtering out non-matching rows before they are shuffled across the network.
- **RocksDB / LevelDB & Apache Cassandra:** LSM-tree engines attach a Bloom filter to each SSTable on disk to avoid expensive random disk seeks when querying a non-existent key.

#### 3. Why We Evaluated It (and Why It Fails for Privacy Gating)
- *Why we tested it:* Because Delta Lake and Apache Iceberg already maintain Bloom filter indexes in their metadata catalogs for file skipping, the obvious question is: *can we just check the existing Bloom filters to see if a candidate record already exists in the table?*
- *Why it fails:* A Bloom filter guarantees zero false negatives for set membership ($x \in S \implies \text{query}(x) = \text{true}$). However, privacy gating requires verifying that a candidate is *not* present ($c_{\text{hist}} = 0$). When the filter produces a false positive, it mistakenly reports that a new, unmasked singleton is already part of an existing cohort ($c_{\text{hist}} \ge 5$). The gate admits the record, permanently committing an exposed individual to cloud storage ($FN > 0$). Furthermore, standard Bloom filters cannot delete elements when rows are updated or removed.

---

### Appendix B: Cuckoo Filters

#### 1. Conceptual Mental Model (The Cuckoo Bird and Pigeonholes)
Bloom filters have a major flaw: you can never delete anything. Cuckoo filters fix this using an idea borrowed from the cuckoo bird (which kicks other birds' eggs out of nests to make room for its own).
- Instead of raw bits, imagine an array of pigeonholes (buckets). Each pigeonhole holds a small fixed number of badges (fingerprints, e.g., 8-bit hashes).
- Each person has exactly **two** pigeonholes where they are allowed to store their badge (Pigeonhole A and Pigeonhole B).
- If Pigeonhole A is free, put your badge there. If Pigeonhole A is full, put it in Pigeonhole B.
- **What if both are full?** The new badge acts like a rude cuckoo bird: it kicks an existing badge out of Pigeonhole A and takes its spot! The kicked-out badge flies over to *its* alternate pigeonhole. If that one is full, it kicks someone else, cascading until everyone finds a spot.
- **Deleting an item:** Because real badges are stored in buckets, deleting an item is simple: find the badge in Pigeonhole A or B and remove it.

```
                    Bucket i1 = h(x)              Bucket i2 = i1 ^ h(fp)
                    +-------------+               +-------------+
New Item X (fp: 42) | [A] [B] [C] |               | [E] [F] [G] |
                    | [D] (FULL!) |               | [ ] (FREE!) |
                    +-------------+               +-------------+
                           |                             ^
                           | 1. Kicks out [D]            | 2. [D] moves to alternate
                           +-----------------------------+
```

#### 2. Where It Is Used in Real Database & Lakehouse Systems
- **Apache Doris & StarRocks:** Modern MPP cloud data warehouses use Cuckoo filters for runtime join filters instead of Bloom filters because Cuckoo filters offer faster lookup speeds and better CPU cache locality under high load factors ($>90\%$).
- **Redis (RedisBloom module):** Redis provides Cuckoo filters as a core module for caching layers where applications need probabilistic membership testing with full support for deleting expired or deleted keys.
- **Modern Key-Value Stores & LSM-trees:** Systems replacing Bloom filters with Cuckoo filters to avoid rebuilding entire SSTable filter files when keys are updated or deleted (`MERGE INTO`).

#### 3. Why We Evaluated It (and Why It Fails for Privacy Gating)
- *Why we tested it:* Lakehouse tables are mutable—they receive updates and deletes (`MERGE INTO`, GDPR Right to Be Forgotten). Because Bloom filters cannot handle deletions, we evaluated whether Cuckoo filters could serve as a dynamically mutable membership gate.
- *Why it fails:* While Cuckoo filters solve the deletion limitation, they still only store small 8-bit or 12-bit fingerprints. Two completely different records can produce the identical fingerprint and hash to the same bucket. The filter still has a non-zero false positive rate ($\epsilon \approx 2b / 2^f$). In privacy admission, any false positive still results in admitting an unmasked singleton ($FN > 0$).

---

### Appendix C: Cardinality & Set-Intersection Sketches (HyperLogLog++ and Apache DataSketches Theta Sketches)

#### 1. Conceptual Mental Model

##### Part 1: HyperLogLog (The Coin Flip Streak Trick)
How can you estimate how many unique people attended a massive concert without writing down a single name?
- Ask every person who enters to flip a fair coin until they get a "Tails", and record the number of consecutive "Heads" they got before the Tails.
- Getting 1 Head in a row (H, T) happens 1 in 2 times.
- Getting 2 Heads in a row (H, H, T) happens 1 in 4 times.
- Getting 5 Heads in a row happens 1 in 32 times.
- Getting 20 Heads in a row happens 1 in a million times!
- At the end of the concert, you find the person with the longest streak. If the record is 20 Heads, you can reasonably estimate that roughly a million people attended! If only 100 people attended, the chance of anyone getting 20 Heads in a row is practically zero.

*How the computer does this:* Instead of flipping coins, it runs each record through a hash function that turns the data into a 64-bit string of 0s and 1s. A 0 is "Heads", and a 1 is "Tails". Counting the number of leading zeros is identical to counting consecutive coin flips.

*Why we need multiple buckets:* To prevent lucky outliers from ruining the estimate, HLL divides people into 16,384 separate line-ups (registers) based on the first few bits of their hash. Each line-up tracks its own record for leading zeros, and they are combined using a harmonic mean.

```
Record Hash (64-bit):
[ 0 1 0 0 1 1 0 1 0 0 1 0 1 1 ] [ 0 0 0 0 1 0 1 1 0 1 1 0 ... ]
<--- 14 bits: Register j --->   <--- 50 bits: Count leading zeros --->
      j = 4,939                       4 zeros before first '1' => rho = 5

Register Table (m = 16,384):
Register 0: [ 6 ]  |  Register 1: [ 3 ]  | ... | Register 4,939: max(prev, 5)
```

##### Part 2: Theta Sketches (The Uniform Hash Sieve & Dynamic Cutoff)
Imagine trying to count how many fish are in an enormous lake. Instead of catching all 2 million fish, you set a rule:
- Every fish is assigned a random number between 0.0 and 1.0.
- You keep a net that only holds the 4,096 smallest numbers you've ever seen.
- As more fish swim by, your net fills up. To keep only the 4,096 smallest, your cutoff threshold $\theta$ gets pushed down: with 2.37 million fish, the 4,096th smallest number will be around $\theta \approx 0.0017$.
- To estimate the total fish in the lake, you simply calculate $\hat{N} = \frac{4,096}{\theta} \approx 2,371,699$.
- **Set Intersections ($A \cap B$):** If you want to know how many fish exist in both Lake A and Lake B, you take the lower of their two cutoffs ($\min(\theta_A, \theta_B)$), look at the fish whose numbers appear in both nets below that cutoff, and divide by the cutoff:
  $$\widehat{|A \cap B|} = \frac{|S_A \cap S_B|}{\min(\theta_A, \theta_B)}$$

```
Lake A (Table: 2.37M rows)       ---> Net A retains 4,096 hashes with threshold θ_A ≈ 0.0017
Lake B (Arriving row: 1 record)   ---> Hash h(b) tested against θ_A

If h(b) matches even 1 sampled hash:
Estimated Count = 1 / θ_A = 1 / 0.0017 ≈ 579 records! (Discretization Explosion)
```

#### 2. Where They Are Used in Real Database & Lakehouse Systems
- **Apache Iceberg (Puffin Metadata Files):**
  Apache Iceberg defines an official auxiliary file format called **Puffin (`.puffin`)**. Puffin files store statistics that are too large to fit in Iceberg manifest files. Iceberg standardizes on **Apache DataSketches Theta Sketches** using the official blob type identifier `apache-datasketches-theta-v1`. Distributed query engines (such as Trino, Amazon Athena, and Presto) read these Puffin files during cost-based optimization (CBO) to estimate column Number of Distinct Values (NDV) and join cardinalities without scanning columnar Parquet data. Iceberg also stores **Bloom filters** inside Puffin files for point data skipping.
- **Apache Druid & Apache Pinot:**
  Real-time streaming OLAP engines natively implement **Apache DataSketches Theta Sketches and HLL sketches** as core ingestion aggregators. Streaming ingest pipelines pre-aggregate incoming event streams into Theta sketches per time chunk. Distributed query brokers then evaluate multi-segment set operations using SQL functions like `THETA_SKETCH_INTERSECT(sketch_a, sketch_b)`, `THETA_SKETCH_UNION`, and `THETA_SKETCH_NOT`, computing unique cross-segment user counts across hundreds of nodes in milliseconds.
- **Delta Lake & Databricks:**
  Delta Lake natively embeds **Bloom filter indexes** (`CREATE BLOOMFILTER INDEX ON TABLE ...`) in Parquet file footers and transaction log metadata to prune files during point queries on high-cardinality keys. For cardinality estimation, Databricks Runtime provides native **HyperLogLog++** via `approx_count_distinct(col)` and Databricks SQL native HLL sketch aggregation functions (`hll_sketch_agg`, `hll_sketch_estimate`, `hll_union`).
- **Google BigQuery & Google Analytics 4 (GA4):**
  BigQuery natively implements HyperLogLog++ functions (`HLL_COUNT.INIT`, `HLL_COUNT.MERGE`, `HLL_COUNT.EXTRACT`). Google Analytics 4 runs its global multi-billion-row unique user counting, cross-channel attribution reporting, and daily active user dashboards on top of BigQuery's HLL++ engine behind an aggregation shield.
- **Snowflake & Amazon Redshift:**
  Snowflake implements approximate distinct counting and set sketches via `APPROX_COUNT_DISTINCT()`, `HLL()`, `HLL_ACCUMULATE()`, and `HLL_COMBINE()`.
- **Redis (`PFADD`, `PFCOUNT`):**
  Provides standard HyperLogLog structures using 12 KB to count up to $2^{64}$ unique elements.

#### 3. Why We Evaluated Them (and Why They Fail for Privacy Gating)
- *Why we tested them:* Lakehouse engines (Iceberg, Delta Lake) and streaming databases (Druid, Pinot) already have native support for Bloom filters, HLL++, and Theta sketches in their metadata catalogs. Could we use these existing sketches to estimate cohort frequencies $c_{\text{hist}} \ge 5$ inline?
- *Why HLL++ fails:* In HLL++, standard error directly depends on table cardinality $N$: $\sigma = N \cdot \text{RSE} \approx 2,371,699 \times \frac{1.04}{128} \approx \mathbf{19,270 \text{ records}}$. Furthermore, the discrete jump caused by a single register increment is $\Delta \approx \frac{N}{2 \alpha_m m} \approx \mathbf{100 \text{ records}}$. An error margin of thousands of records completely obliterates the $k=5$ threshold, making it impossible to detect whether an incoming singleton is unobserved ($c_{\text{hist}}=0$) or safe.
- *Why Theta Sketches fail:* In Theta sketches, intersecting a 2.37M table with a single candidate suffers from the sampling rate $\theta_A \approx 0.0017$. Any false hash collision scales up by $\frac{1}{\theta_A} \approx 579$, immediately exceeding $k=5$ by two orders of magnitude.
- *Why GA4 and BI tools can use them:* GA4 operates behind an **aggregation barrier** where a variance of $\pm 12$ or $\pm 100$ users only shifts a dashboard summary metric. In our lakehouse setting, there is no aggregation barrier; a sketch error writes an identifiable human record directly into Amazon S3 Parquet storage.

---

### Appendix D: Fréchet-Hoeffding Copula Lower Bounds

#### 1. Conceptual Mental Model (The Worst-Case Restaurant Deficits)
Imagine you run a restaurant and check your daily sales:
- 50% of customers ordered coffee.
- 60% of customers ordered dessert.
Someone asks: *"What is the absolute minimum percentage of customers who ordered BOTH coffee and dessert?"*
Think about the people who did *not* order:
- 50% did not order coffee (deficit 1).
- 40% did not order dessert (deficit 2).
In the worst possible case where those two non-ordering groups never overlap, you lose $50\% + 40\% = 90\%$ of customers. That means at least $100\% - 90\% = 10\%$ of customers *must* have ordered both!
That 10% is the Fréchet lower bound: $\mathcal{L} = \max(0, 100\% - \text{sum of deficits})$.

```
Restaurant Case (Coarse Marginals):
[====== Coffee: 50% ======][-- Deficit: 50% --]
[======== Dessert: 60% ========][-- Deficit: 40% --]
Worst-case sum of deficits = 50% + 40% = 90%
Overlap Lower Bound = 100% - 90% = 10% > 0 (Bound holds!)

Quasi-Identifier Case (High Cardinality):
[ ZIP 94107: 0.05% ][----------------- Deficit: 99.95% -----------------]
[ Birth Date: 0.003% ][---------------- Deficit: 99.997% ----------------]
Worst-case sum of deficits = 99.95% + 99.997% = 199.947% >> 100%
Overlap Lower Bound = max(0, 100% - 199.947%) = 0% (COLLAPSES TO ZERO!)
```

#### 2. Where It Is Used in Real Database & Lakehouse Systems
- **PostgreSQL Query Planner:** PostgreSQL maintains 1D single-column histograms in `pg_statistic`. When an SQL query has multiple predicates (`WHERE age = 45 AND zip = 10001 AND diagnosis = 'Flu'`), the optimizer must estimate the result size to choose between an index scan or a hash join. Unless extended statistics (`CREATE STATISTICS`) are manually created, the optimizer falls back on independence multiplication or Fréchet copula bounds to bound selectivity.
- **Apache Spark Catalyst Optimizer:** Estimates intermediate table cardinalities for join reordering and broadcast decisions using single-column table statistics (`ANALYZE TABLE COMPUTE STATISTICS FOR COLUMNS`).
- **DuckDB & SQLite:** Use analytical selectivity bounds to estimate filter output sizes without executing subqueries.

#### 3. Why We Evaluated It (and Why It Fails for Privacy Gating)
- *Why we tested it:* Database optimizers estimate multi-column frequency purely from catalog metadata without scanning data files. Could we use the optimizer's worst-case Fréchet lower bound to mathematically prove that a candidate row has historical count $c_{\text{hist}} \ge 5$?
- *Why it fails:* On high-cardinality quasi-identifiers (like 5-digit ZIP codes with $P < 0.1\%$ and birth dates with $P < 0.3\%$), the deficits sum to $1.996 \ge 1$. For any realistic combination of 2 or more quasi-identifiers, the lower bound collapses to exactly **zero** ($\mathcal{L} \equiv 0$). The formula predicts 0 matching rows for every single query, rejecting 100% of all valid batches.

---

### Appendix E: Morton Space-Filling Curves (Z-Order)

#### 1. Conceptual Mental Model (Weaving a 1D String Through a Multi-D Grid)
Computers are very fast at searching a 1D list: if you have numbers sorted from 1 to 1,000,000, binary search finds any number in 20 steps.
But in databases, records have multiple dimensions (Age, ZIP code, Income, Timestamp). How do you sort multi-dimensional points along a single 1D line without losing spatial locality?
Morton's trick (Z-Order) is simple: write the coordinates in binary and shuffle their bits like a deck of cards!
- Take the first coordinate $X = 3$ (binary `11`) and second coordinate $Y = 2$ (binary `10`).
- Interleave their bits: first bit of Y (`1`), first bit of X (`1`), second bit of Y (`0`), second bit of X (`1`).
- The resulting number is `1101` (binary) = 13 (decimal).
If you connect the numbers 0, 1, 2, 3... in order on a grid, the path traces a recursive 'Z' shape that covers the entire space.

```
2D Grid Bit Interleaving:
      X=0 (00)   X=1 (01)   X=2 (10)   X=3 (11)
Y=3   [  10  ]   [  11  ]   [  14  ]   [  15  ]
Y=2   [   8  ]   [   9  ]   [  12  ]   [  13  ]  <-- X=3, Y=2 => z = 13 (1101_2)
Y=1   [   2  ]   [   3  ]   [   6  ]   [   7  ]
Y=0   [   0  ]   [   1  ]   [   4  ]   [   5  ]
      (Tracing 0 -> 1 -> 2 -> 3 -> 4... traces recursive 'Z' patterns)

1D Catalog Metadata Line:
[ File #1: z in [5, 27] ] <--- VOID GAP: z in [28, 35] ---> [ File #2: z in [36, 58] ]
                               (No files exist here! 
                                Count is 0 with 0 S3 reads!)
```

#### 2. Where It Is Used in Real Database & Lakehouse Systems
- **Delta Lake (`OPTIMIZE table ZORDER BY (col1, col2, ...)`):** The primary multi-dimensional clustering mechanism in Databricks and Delta Lake. Rows are sorted along the Morton space-filling curve before writing Parquet files. Delta transaction logs record $[z_{\min}, z_{\max}]$ per file, enabling multi-column data skipping.
- **Apache Iceberg:** Supports Z-order clustering via Spark maintenance procedures (`rewrite_data_files` with `sort_order => 'zorder(col1, col2)'`).
- **Apache Hudi:** Implements Z-order and Hilbert curve clustering in RFC-28 for layout optimization in object storage.
- **Google Cloud Spanner & Amazon DynamoDB:** Use space-filling curves to interleave multi-attribute secondary keys onto 1D partitioned key ranges.

#### 3. Why We Evaluated It (and Why It Partially Fails)
- *Why we tested it:* Delta Lake and Apache Iceberg already calculate and store $[z_{\min}, z_{\max}]$ in catalog metadata! We tested whether we could use these existing metadata intervals to check privacy without reading files.
- *Where it succeeds (Theorem 3):* If a new row's 1D Morton value falls in a void gap between all file intervals, it cannot exist in any file. This is verified with a binary search on file metadata in $O(\log M)$ time, with **0 bytes of disk reads**.
- *Where it fails (Theorem 4):* In 7 dimensions with 16-bit values, the coordinate space has $2^{112} \approx 5 \times 10^{33}$ cells. Real files cover less than $10^{-28}$ of that volume. The 1D interval between the first and last record of a file spans mostly empty space ("dead space" $> 99.999\%$). An unseen combination (a "Cartesian spoof") can easily fall inside a file's 1D range without matching any real row in it. This triggers a false alarm and forces an expensive S3 scan.

---

### Appendix F: Deterministic In-Memory Prefix Tries

#### 1. Conceptual Mental Model (The Phone Contact Auto-Complete)
When you search for a contact on your phone and type "J-O-H-N", your phone doesn't scan all 5,000 contacts one by one. It jumps to the 'J' folder, then the 'O' folder, then 'H', then 'N'.
An in-memory prefix trie for data rows works the exact same way, but with column values instead of letters:
- Level 1: Age (e.g., node 45)
- Level 2: ZIP code (e.g., node 94107)
- Level 3: Gender (e.g., node 'F')
- At the leaf: the exact count of how many matching records exist in the table.

```
                      [ Root ]
                      /      \
            Age: [ 45 ]      Age: [ 62 ]
                /                  \
      ZIP: [ 94107 ]             ZIP: [ 10001 ]
          /        \                   \
   Gender: ['F']  Gender: ['M']     Gender: ['F']
         |              |                 |
  Count: 12 (Safe) Count: 1 (Singleton!) Count: 8 (Safe)

Lookup: Exactly 3 pointer hops (O(d)), whether table has 10k or 10M rows!
Memory: 558,450 classes compressed to 1.18M shared nodes => only 3.2 MB RAM!
```

#### 2. Where It Is Used in Real Database & Lakehouse Systems
- **DuckDB (Adaptive Radix Tree - ART):** DuckDB uses ART as its primary in-memory index structure for primary keys, foreign keys, and fast point lookups (Neumann et al., HyPer / Umbra database engines).
- **Linux Kernel Network Stack:** Radix tries are used for Longest Prefix Match (LPM) in IP routing tables, forwarding millions of network packets per second with fixed pointer lookups.
- **RocksDB & LMDB:** Use prefix tries in MemTables and cursor iterators for fast prefix seeking and range scans.

#### 3. Why We Chose It for Our Solution (Theorem 5)
- *The Algorithmic Advantage:* Unlike hash tables (which can suffer from hash collisions and memory fragmentation) or B-trees (which require $O(\log N)$ comparisons), a prefix trie gives exact, collision-free lookups in strictly $O(d)$ pointer steps, completely independent of table size $N$.
- *How the Hybrid Engine Works:*
  1. **Stage 1 (Low-D Spatial Gate):** We group columns into small correlated sets of 2 or 3 attributes (using Normalized Mutual Information). Outliers in empty Morton gaps are dropped immediately ($O(1)$ time, 0 disk reads).
  2. **Stage 2 (Prefix Trie):** Records that pass Stage 1 are checked in the in-memory prefix trie in $O(d)$ time.
  3. This achieves 100% exact agreement with a full scan in **0.42 milliseconds**, with **0 bytes of disk reads** from S3.

---

### Appendix G: Master Matrix: Server Technologies Across Database & Lakehouse Engines

| Database / Engine | Data Structure Used | Storage Location / Syntax | Normal Production Use Case | Why It Cannot Be Used for Privacy Admission |
| :--- | :--- | :--- | :--- | :--- |
| **Delta Lake / Databricks** | Bloom Filter Index | Parquet footer / `CREATE BLOOMFILTER INDEX` | Skipping files on high-cardinality point queries (`user_id = 'X'`) | False positives ($FP > 0$) invert into privacy leaks ($FN > 0$): an unmasked singleton is admitted as safe. |
| **Delta Lake / Databricks** | HyperLogLog++ | In-memory / `approx_count_distinct`, `hll_sketch_agg` | Estimating column distinct values (NDV) without sorting | Cardinality estimation variance ($\sigma \approx 19,270\text{ records}$, min step $\Delta \approx 100$) completely drowns out the $k=5$ threshold. |
| **Apache Iceberg** | Apache DataSketches (Theta Sketches) | Puffin metadata files (`.puffin`) / `apache-datasketches-theta-v1` | CBO join size planning and distinct count estimation across files | Asymmetric intersection ($N \gg 1$) scaling factor $\frac{1}{\theta} \approx 579$ obliterates the $k=5$ threshold. |
| **Apache Iceberg** | Bloom Filter | Puffin metadata files (`.puffin`) | File pruning without scanning columnar data pages | Same Bloom inversion flaw: admits new singletons on hash collision. Cannot handle row deletions. |
| **Apache Druid & Pinot** | Apache DataSketches (Theta & HLL) | Real-time segment aggregators / `THETA_SKETCH_INTERSECT` | Real-time user segment intersection & retention queries | Designed for aggregate BI metrics, not record-level admission gating. High discretization variance on $|B|=1$. |
| **Google BigQuery / GA4** | HyperLogLog++ | Native scalar functions / `HLL_COUNT.INIT / MERGE` | Global unique visitor counting across billions of click events | Safe in GA4 due to the aggregation shield. Unsafe in lakehouses because raw records are exposed. |
| **PostgreSQL / Spark** | Fréchet-Hoeffding Copula Bounds | Query planner / `pg_statistic` histograms | Estimating multi-predicate selectivity from 1D stats | On quasi-identifiers, deficits sum to $\sum \delta_i \ge 1$, collapsing $\mathcal{L} \equiv 0$ and rejecting 100% of valid batches. |
| **Delta Lake / Iceberg** | Morton Space-Filling Curve (Z-Order) | Parquet file layout / `OPTIMIZE ZORDER BY` | Multidimensional file clustering and catalog data skipping | Works in 2D/3D (void gaps prove $c=0$ in 0 ms). Fails in 4D+ because dead space ($>99.999\%$) triggers false S3 scans. |
| **DuckDB** | Adaptive Radix Tree (ART) | In-memory index pointers | Primary keys, foreign keys, and point index scans | **Our Foundation:** Provides exact, collision-free $O(d)$ lookups in RAM (3.2 MB), completely immune to sketch noise. |
| **Our Hybrid Engine** | **Morton Void Gate + ART Prefix Trie** | In-memory stream gateway | **Inline streaming $k$-anonymity gating ($FN=0, FP=0$)** | **Solves the problem:** Drops outliers in 1D void gaps ($O(1)$), validates surviving rows in ART ($O(d)$) in **0.42 ms** with **0 S3 reads**. |


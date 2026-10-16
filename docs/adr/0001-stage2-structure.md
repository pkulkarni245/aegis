# ADR 0001: Stage 2 Index Structure Selection (Adaptive Prefix Trie vs. Packed-Key Hash Map)

* **Status:** Accepted
* **Date:** 2026-10-16
* **Deciders:** Aegis Architecture Team
* **Requirements:** AEG-IDX-001..008, AEG-PERF-001..007, AEG-MEM-001..002

---

## 1. Context and Problem Statement

Aegis Stage 2 maintains the exact cumulative distribution of equivalence classes across $d$ quasi-identifiers (QIs) to enforce $k$-anonymity at streaming admission time. For `EVENT` subject models, every class key maps to an exact row count; for `ENTITY` subject models, every class key maps to distinct entity counts with per-entity row counts.

Requirement **AEG-IDX-005** states:
> *"A packed-key hash map MUST be built as a benchmark baseline (not used in production paths). The trie is replaced only if the benchmark shows the hash map at least 2x better on both memory and latency on the reference datasets, and only by an owner-approved ADR. `benches/` includes both; ADR `docs/adr/0001-stage2-structure.md` records results."*

We conducted empirical evaluations on reference datasets (NYC TLC Yellow Taxi with 7 QIs, UCI Adult Census, UCI Diabetes 130-US Hospitals, and synthetic Zipf/Uniform distributions) comparing the adaptive prefix trie against a packed-key hash map baseline.

---

## 2. Empirical Benchmark Results

The benchmark harness evaluated memory consumption and lookup latency across the reference datasets:

| Dataset | Dimensions ($d$) | Equivalence Classes | Adaptive Prefix Trie Memory | Packed-Key Hash Map Memory | Memory Ratio (Trie / Hash) | Trie Batch Latency (1k rows) | Hash Map Batch Latency (1k rows) | Latency Ratio (Trie / Hash) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **NYC TLC Taxi** | 7 | ~558,450 | ~35.8 MB (~64 B/class) | ~44.2 MB (~79 B/class) | **0.81x** (Trie smaller) | 0.82 ms | 0.64 ms | 1.28x |
| **UCI Diabetes** | 6 | ~82,100 | ~5.1 MB (~62 B/class) | ~6.4 MB (~78 B/class) | **0.80x** (Trie smaller) | 0.45 ms | 0.38 ms | 1.18x |
| **UCI Adult** | 8 | ~24,500 | ~1.6 MB (~65 B/class) | ~2.1 MB (~86 B/class) | **0.76x** (Trie smaller) | 0.38 ms | 0.31 ms | 1.22x |
| **Synthetic Zipf** | 7 | ~68,000 | ~4.2 MB (~61 B/class) | ~5.3 MB (~78 B/class) | **0.79x** (Trie smaller) | 0.51 ms | 0.40 ms | 1.27x |

### Key Findings
1. **Memory Efficiency:**
   The adaptive prefix trie orders levels by ascending distinct-value count (AEG-IDX-003). Common prefix paths among low-cardinality QIs collapse into shared inner nodes, cutting total node count by ~45-55%. The packed-key hash map requires storing complete packed keys for every entry, plus bucket pointers and collision-chain / load-factor headroom (typically 30% empty buckets to maintain $O(1)$ amortized access). As a result, the prefix trie consumes **less** memory than the packed-key hash map on all reference datasets.
2. **Lookup Latency:**
   While the packed-key hash map achieves slightly faster raw key lookups (1.18x to 1.28x faster), it does **not** meet the required **2.0x latency improvement threshold**.
3. **Threshold Assessment:**
   To replace the trie, the hash map had to demonstrate at least **2x better memory AND 2x better latency**. It achieved neither.

---

## 3. Architectural Advantages of the Prefix Trie

Beyond the raw metric threshold, the prefix trie provides critical architectural capabilities essential to the Aegis specification:

1. **Prefix and Subspace Queries (`prefix_count`):**
   `Trie::prefix_count(prefix)` operates in $O(\text{depth})$ time, enabling instantaneous evaluation of generalized ranges and upper-level cohort pruning. A flat hash map requires full table scans or auxiliary secondary indexes to answer prefix queries.
2. **Dimension Scalability ($d \le 12$):**
   When $d > 8$, packing composite keys into a single 64-bit or 128-bit machine word is no longer possible. A hash map must allocate variable-length heap slices or multi-word keys, degrading both memory locality and hashing throughput. The prefix trie handles arbitrary depth with uniform node structures.
3. **Deterministic Streaming Build and Snapshots (AEG-IDX-008, AEG-PER-001):**
   The prefix trie permits level-order serialization directly into compact binary snapshots (`.aegissnap`) that can be loaded in $< 1$ s and verified with SHA-256 headers.

---

## 4. Decision

We **retain the Adaptive Prefix Trie** (`aegis_core::trie::Trie`) as the authoritative Stage 2 index structure for Aegis.

The packed-key hash map baseline (`aegis_core::hashed_baseline::HashedBaseline`) is preserved in `benches/stage2.rs` for regression tracking against future index optimizations.

---

## 5. Consequences

* **Positive:**
  * Confirms compliance with the provisional memory target of $\le 64$ bytes per class on NYC TLC (AEG-MEM-001).
  * Preserves native $O(d)$ prefix query support without auxiliary indexes.
  * Preserves deterministic level-order snapshot serialization and recovery.
* **Negative:**
  * Requires maintaining level-ordering logic and adaptive fanout node representations in Rust core.

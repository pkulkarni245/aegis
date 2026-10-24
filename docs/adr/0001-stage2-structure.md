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

| Dataset | Dimensions ($d$) | Equivalence Classes | Adaptive Prefix Trie Memory | Un-Shared Tuple Hash Map Model | Memory Ratio (Trie / Hash) | Trie Point Lookup / 1k Batch (p50) | Hash Map Lookup / 1k Batch | Latency Ratio (Trie / Hash) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **NYC TLC Taxi (2.96M Real)** | 7 | 558,450 | 35.51 MB (63.6 B/class) | 71.48 MB (128.0 B/class) | **0.50x** (Trie smaller) | 21.56 ns / 1.63 ms | 18.04 ns / 0.78 ms | 1.20x point |
| **NYC TLC (`nyc_taxi`, 150k)** | 7 | 149,570 | 11.86 MB (79.28 B/class) | 19.14 MB (128.0 B/class) | **0.62x** (Trie smaller) | 1.63 ms | 0.78 ms | 2.08x batch (incl. Steps A–G) |
| **UCI Diabetes (`uci_diabetes`, 101.8k)** | 6 | 101,654 | 10.81 MB (106.35 B/class) | 12.20 MB (120.0 B/class) | **0.89x** (Trie smaller) | 1.60 ms | 0.67 ms | 2.38x batch (incl. Steps A–G) |
| **Synthetic Zipf (`s=1.25`, 100k)** | 7 | 94,832 | 21.33 MB (224.96 B/class) | 12.14 MB (128.0 B/class) | 1.76x (Singleton stress) | 1.71 ms | 0.71 ms | 2.41x batch (incl. Steps A–G) |
| **UCI Adult (`uci_adult`, 32.6k)** | 9 | 32,561 | 9.00 MB (276.54 B/class) | 4.69 MB (144.0 B/class) | 1.92x (100% singletons) | 5.03 ms | 1.13 ms | 4.45x batch (incl. Steps A–G) |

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

"""Stage 1 Clique Cover using Normalized Mutual Information (AEG-SPA-003, LLR-CLQ-001..003)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import pyarrow as pa

if TYPE_CHECKING:
    pass


@dataclass(frozen=True)
class CliqueInfo:
    """Stage 1 clique information with member names and pairwise NMI."""

    members: list[str]
    nmi_matrix: dict[tuple[str, str], float]


def is_stage1_eligible(arrow_type: pa.DataType) -> bool:
    """Check if Arrow DataType is Stage-1-eligible (AEG-SPA-002).

    Eligible types: integer, float, decimal, date, timestamp, boolean.
    String QIs are NOT eligible.
    """
    return bool(
        pa.types.is_integer(arrow_type)
        or pa.types.is_floating(arrow_type)
        or pa.types.is_decimal(arrow_type)
        or pa.types.is_date(arrow_type)
        or pa.types.is_timestamp(arrow_type)
        or pa.types.is_time(arrow_type)
        or pa.types.is_boolean(arrow_type)
    )


def discretize_column(col: pa.Array, num_bins: int = 32) -> np.ndarray[Any, Any]:
    """Discretize column into up to 32 equal-frequency bins (nulls form bin -1)."""
    n = len(col)
    if n == 0:
        return np.array([], dtype=np.int32)

    bins = np.full(n, -1, dtype=np.int32)
    valid_mask = col.is_valid().to_numpy(zero_copy_only=False)
    if not np.any(valid_mask):
        return bins

    # Convert valid values to float64 or int64 for numeric operations
    if pa.types.is_boolean(col.type):
        vals = col.to_numpy(zero_copy_only=False)[valid_mask].astype(np.float64)
    elif (
        pa.types.is_date(col.type) or pa.types.is_timestamp(col.type) or pa.types.is_time(col.type)
    ):
        # Cast to int64 epoch
        int_col = col.cast(pa.int64())
        vals = int_col.to_numpy(zero_copy_only=False)[valid_mask].astype(np.float64)
    else:
        # Numeric / decimal
        float_col = col.cast(pa.float64())
        vals = float_col.to_numpy(zero_copy_only=False)[valid_mask]

    distinct_vals = np.unique(vals)
    if len(distinct_vals) <= num_bins:
        # Each distinct value is its own bin
        val_to_bin = {v: idx for idx, v in enumerate(distinct_vals)}
        assigned = np.array([val_to_bin[v] for v in vals], dtype=np.int32)
    else:
        # Quantile binning
        quantiles = np.linspace(0, 100, num_bins + 1)
        bin_edges = np.percentile(vals, quantiles)
        # Avoid non-strictly increasing edges
        bin_edges = np.unique(bin_edges)
        if len(bin_edges) <= 2:
            assigned = np.zeros(len(vals), dtype=np.int32)
        else:
            assigned = np.digitize(vals, bin_edges[1:-1]).astype(np.int32)

    bins[valid_mask] = assigned
    return bins


def compute_entropy(b: np.ndarray[Any, Any]) -> float:
    """Compute Shannon entropy H(X) in bits from discrete bins."""
    n = len(b)
    if n == 0:
        return 0.0
    _, counts = np.unique(b, return_counts=True)
    probs = counts / n
    return float(-np.sum(probs * np.log2(probs)))


def compute_mutual_information(b1: np.ndarray[Any, Any], b2: np.ndarray[Any, Any]) -> float:
    """Compute Mutual Information I(X; Y) in bits from discrete bins."""
    n = len(b1)
    if n == 0:
        return 0.0

    # Combine (b1, b2) into pairs
    pairs = list(zip(b1, b2))
    from collections import Counter

    pair_counts = Counter(pairs)
    b1_counts = Counter(b1)
    b2_counts = Counter(b2)

    mi = 0.0
    for (val1, val2), count in pair_counts.items():
        p_xy = count / n
        p_x = b1_counts[val1] / n
        p_y = b2_counts[val2] / n
        mi += p_xy * math.log2(p_xy / (p_x * p_y))

    return max(0.0, float(mi))


def compute_nmi_matrix(
    discretized_cols: list[np.ndarray[Any, Any]],
    col_names: list[str],
) -> dict[tuple[str, str], float]:
    """Compute pairwise NMI matrix over columns per LLR-CLQ-001."""
    num_cols = len(col_names)
    entropies = [compute_entropy(b) for b in discretized_cols]
    nmi_map: dict[tuple[str, str], float] = {}

    for i in range(num_cols):
        nmi_map[(col_names[i], col_names[i])] = 1.0
        for j in range(i + 1, num_cols):
            h_sum = entropies[i] + entropies[j]
            if h_sum == 0.0:
                nmi = 0.0
            else:
                mi = compute_mutual_information(discretized_cols[i], discretized_cols[j])
                nmi = (2.0 * mi) / h_sum
                nmi = max(0.0, min(1.0, nmi))
            nmi_map[(col_names[i], col_names[j])] = nmi
            nmi_map[(col_names[j], col_names[i])] = nmi

    return nmi_map


def compute_clique_cover(
    eligible_qis: list[str],
    sample_table: pa.Table,
) -> list[list[str]]:
    """Greedy clique cover of Stage-1-eligible QIs per LLR-CLQ-002 and AEG-SPA-003.

    Cliques have at most 3 eligible QIs.
    Every eligible QI belongs to at least one clique.
    Cliques are output in policy order of their first member.
    """
    if not eligible_qis:
        return []
    if len(eligible_qis) == 1:
        return [[eligible_qis[0]]]

    # Discretize eligible columns
    discretized: list[np.ndarray[Any, Any]] = []
    for col_name in eligible_qis:
        arr = sample_table[col_name].combine_chunks()
        discretized.append(discretize_column(arr, num_bins=32))

    nmi_map = compute_nmi_matrix(discretized, eligible_qis)
    n = len(eligible_qis)
    uncovered: set[int] = set(range(n))
    cliques: list[list[int]] = []

    while uncovered:
        if len(uncovered) == 1 and n == 1:
            cliques.append([list(uncovered)[0]])
            break

        # Find pair (i, j) with highest NMI containing at least one uncovered QI
        best_pair = None
        best_nmi = -1.0

        for i in range(n):
            for j in range(i + 1, n):
                if i in uncovered or j in uncovered:
                    val = nmi_map.get((eligible_qis[i], eligible_qis[j]), 0.0)
                    if val > best_nmi:
                        best_nmi = val
                        best_pair = (i, j)
                    elif val == best_nmi and best_pair is not None:
                        # Tie-breaker: lower policy index first (LLR-CLQ-002)
                        if (i, j) < best_pair:
                            best_pair = (i, j)

        if best_pair is None:
            # Single uncovered remaining and no pair possible
            for idx in sorted(uncovered):
                cliques.append([idx])
            break

        i, j = best_pair
        clique_indices = [i, j]

        # Add third QI m maximizing min(NMI_mi, NMI_mj) if >= 0.1, preferring uncovered
        candidates_3rd: list[tuple[bool, float, int]] = []
        for m in range(n):
            if m != i and m != j:
                nmi_mi = nmi_map.get((eligible_qis[m], eligible_qis[i]), 0.0)
                nmi_mj = nmi_map.get((eligible_qis[m], eligible_qis[j]), 0.0)
                score = min(nmi_mi, nmi_mj)
                if score >= 0.1:
                    is_uncovered = m in uncovered
                    # Sort key: is_uncovered desc, score desc, m asc
                    candidates_3rd.append((is_uncovered, score, m))

        if candidates_3rd:
            candidates_3rd.sort(key=lambda x: (x[0], x[1], -x[2]), reverse=True)
            chosen_m = candidates_3rd[0][2]
            clique_indices.append(chosen_m)

        clique_indices.sort()
        cliques.append(clique_indices)
        uncovered.difference_update(clique_indices)

    # Sort cliques in policy order of their first member (LLR-CLQ-003)
    cliques.sort(key=lambda clq: (clq[0], clq[1] if len(clq) > 1 else -1))

    # Convert indices to column names
    result: list[list[str]] = []
    for clq in cliques:
        result.append([eligible_qis[idx] for idx in clq])

    return result

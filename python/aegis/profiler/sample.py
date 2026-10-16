"""Data sampling and summary statistics for the Aegis Profiler (AEG-PRO-001)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import pyarrow as pa

if TYPE_CHECKING:
    from aegis.adapters.base import StorageAdapter


@dataclass(frozen=True)
class ColumnSampleStats:
    """Summary statistics for a column in the sample."""

    name: str
    total_rows: int
    non_null_count: int
    null_count: int
    distinct_count: int
    uniqueness: float
    repetition_ratio: float


def collect_sample(
    adapter: StorageAdapter,
    sample_size: int = 10_000,
    seed: int = 42,
) -> pa.Table:
    """Collect an Arrow sample from the adapter."""
    return adapter.sample(rows=sample_size, seed=seed)


def compute_sample_stats(table: pa.Table) -> dict[str, ColumnSampleStats]:
    """Compute per-column cardinality, nullability, and uniqueness over the sample."""
    stats: dict[str, ColumnSampleStats] = {}
    total = table.num_rows

    for name in table.column_names:
        col = table[name]
        null_cnt = col.null_count
        non_null = total - null_cnt

        if non_null == 0:
            distinct_cnt = 0
            uniqueness = 0.0
            repetition = 1.0
        else:
            # Compute distinct count using pyarrow.compute
            import pyarrow.compute as pc

            distinct_cnt = len(pc.unique(col.drop_null()))
            uniqueness = distinct_cnt / non_null
            repetition = non_null / distinct_cnt if distinct_cnt > 0 else 1.0

        stats[name] = ColumnSampleStats(
            name=name,
            total_rows=total,
            non_null_count=non_null,
            null_count=null_cnt,
            distinct_count=distinct_cnt,
            uniqueness=uniqueness,
            repetition_ratio=repetition,
        )

    return stats

"""Distributed engine helper for Apache Spark and Ray per Topology T3.

Executors compute per-partition candidate class counts and provenance sources using a
broadcast snapshot and Stage 1 bounds. The driver merges per-class counts before
deciding admission vs quarantine to prevent over-quarantining classes split across partitions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, Iterable, List, Optional, Set, Tuple

import pyarrow as pa

if TYPE_CHECKING:
    from aegis.gate import AegisGate

logger = logging.getLogger("aegis.distributed.spark")


@dataclass
class PartitionSummary:
    """Summary of candidate class counts and provenance sources for a single partition."""

    partition_id: int
    total_rows: int
    class_counts: Dict[Tuple[Any, ...], int] = field(default_factory=dict)
    class_sources: Dict[Tuple[Any, ...], Set[str]] = field(default_factory=dict)


@dataclass
class DriverDecisions:
    """Authoritative driver decision map mapping class key tuples to verdicts."""

    class_verdicts: Dict[Tuple[Any, ...], str] = field(default_factory=dict)
    class_reasons: Dict[Tuple[Any, ...], str] = field(default_factory=dict)
    merged_counts: Dict[Tuple[Any, ...], int] = field(default_factory=dict)
    merged_sources: Dict[Tuple[Any, ...], Set[str]] = field(default_factory=dict)


def extract_class_key_tuple(
    batch: pa.RecordBatch,
    row_idx: int,
    qi_indices: List[int],
) -> Tuple[Any, ...]:
    """Extract a hashable class key tuple of python values for a given row."""
    vals: List[Any] = []
    for col_idx in qi_indices:
        col = batch.column(col_idx)
        val = col[row_idx].as_py()
        vals.append(val)
    return tuple(vals)


def compute_partition_summary(
    batch: pa.RecordBatch,
    qi_columns: List[str],
    provenance_column: Optional[str] = None,
    partition_id: int = 0,
) -> PartitionSummary:
    """Compute per-class candidate row counts and source identities for a single partition batch.

    This function is executed locally on worker nodes / executors without inter-node shuffle.
    """
    total_rows = batch.num_rows
    if total_rows == 0:
        return PartitionSummary(partition_id=partition_id, total_rows=0)

    schema = batch.schema
    qi_indices: List[int] = [schema.get_field_index(col) for col in qi_columns]
    prov_idx: Optional[int] = (
        schema.get_field_index(provenance_column) if provenance_column else None
    )

    class_counts: Dict[Tuple[Any, ...], int] = {}
    class_sources: Dict[Tuple[Any, ...], Set[str]] = {}

    for r in range(total_rows):
        ck = extract_class_key_tuple(batch, r, qi_indices)
        class_counts[ck] = class_counts.get(ck, 0) + 1

        if prov_idx is not None:
            prov_val = batch.column(prov_idx)[r].as_py()
            if prov_val is not None:
                src_str = str(prov_val)
                if ck not in class_sources:
                    class_sources[ck] = set()
                class_sources[ck].add(src_str)

    return PartitionSummary(
        partition_id=partition_id,
        total_rows=total_rows,
        class_counts=class_counts,
        class_sources=class_sources,
    )


def driver_merge_summaries(
    summaries: Iterable[PartitionSummary],
) -> Tuple[Dict[Tuple[Any, ...], int], Dict[Tuple[Any, ...], Set[str]], int]:
    """Merge per-partition class counts and distinct sources on the driver.

    Returns (merged_counts, merged_sources, total_rows).
    """
    merged_counts: Dict[Tuple[Any, ...], int] = {}
    merged_sources: Dict[Tuple[Any, ...], Set[str]] = {}
    total_rows = 0

    for summary in summaries:
        total_rows += summary.total_rows
        for ck, count in summary.class_counts.items():
            merged_counts[ck] = merged_counts.get(ck, 0) + count

        for ck, sources in summary.class_sources.items():
            if ck not in merged_sources:
                merged_sources[ck] = set()
            merged_sources[ck].update(sources)

    return merged_counts, merged_sources, total_rows


def driver_decide(
    gate: AegisGate,
    merged_counts: Dict[Tuple[Any, ...], int],
    merged_sources: Dict[Tuple[Any, ...], Set[str]],
) -> DriverDecisions:
    """Evaluate merged candidate class counts on the driver against Stage 1/Stage 2 index.

    Determines whether classes split across distributed partitions meet k-anonymity and
    provenance diversity requirements.
    """
    assert gate.engine is not None
    k = gate.policy.k
    prov_cfg = gate.policy.provenance
    min_sources = int(prov_cfg["min_distinct_sources"]) if prov_cfg else 1

    class_verdicts: Dict[Tuple[Any, ...], str] = {}
    class_reasons: Dict[Tuple[Any, ...], str] = {}

    # Query historical Stage 2 counts in a single vectorized probe batch
    hist_map: Dict[Tuple[Any, ...], int] = {}
    keys_list = list(merged_counts.keys())
    if keys_list:
        qi_cols = [str(q["column"]) for q in gate.policy.quasi_identifiers]
        schema = gate.adapter.describe_schema()
        probe_arrays: List[pa.Array] = []
        probe_names: List[str] = []
        for idx, col in enumerate(qi_cols):
            col_vals = [ck[idx] for ck in keys_list]
            if schema.get_field_index(col) >= 0:
                probe_arrays.append(pa.array(col_vals, type=schema.field(col).type))
            else:
                probe_arrays.append(pa.array(col_vals))
            probe_names.append(col)
        try:
            probe_batch = pa.RecordBatch.from_arrays(probe_arrays, names=probe_names)
            counts_res = gate.engine.query_class_counts(probe_batch)
            for ck, (_, h_cnt) in zip(keys_list, counts_res):
                hist_map[ck] = int(h_cnt)
        except Exception:
            hist_map = {}

    for ck, cand_count in merged_counts.items():
        distinct_src_count = len(merged_sources.get(ck, set()))
        hist_count = hist_map.get(ck, 0)

        if prov_cfg and distinct_src_count < min_sources:
            # Provenance diversity failed
            class_verdicts[ck] = "QUARANTINED"
            class_reasons[ck] = "PROVENANCE"
        elif cand_count + hist_count >= k:
            # Admission satisfied via merged partition + Stage 2 historical counts
            class_verdicts[ck] = "ADMITTED"
            class_reasons[ck] = "NONE"
        else:
            # Below k threshold
            class_verdicts[ck] = "QUARANTINED"
            class_reasons[ck] = "BELOW_K"

    return DriverDecisions(
        class_verdicts=class_verdicts,
        class_reasons=class_reasons,
        merged_counts=merged_counts,
        merged_sources=merged_sources,
    )


def apply_driver_decisions_to_batch(
    batch: pa.RecordBatch,
    qi_columns: List[str],
    decisions: DriverDecisions,
) -> Tuple[Optional[pa.RecordBatch], Optional[pa.RecordBatch]]:
    """Partition-level filter applying authoritative driver decisions.

    Produces admitted and quarantined batches per partition.
    """
    num_rows = batch.num_rows
    if num_rows == 0:
        return None, None

    schema = batch.schema
    qi_indices: List[int] = [schema.get_field_index(col) for col in qi_columns]

    admitted_indices: List[int] = []
    quarantined_indices: List[int] = []

    for r in range(num_rows):
        ck = extract_class_key_tuple(batch, r, qi_indices)
        verdict = decisions.class_verdicts.get(ck, "QUARANTINED")
        if verdict == "ADMITTED":
            admitted_indices.append(r)
        else:
            quarantined_indices.append(r)

    admitted_batch = (
        batch.take(pa.array(admitted_indices, type=pa.int64())) if admitted_indices else None
    )
    quarantined_batch = (
        batch.take(pa.array(quarantined_indices, type=pa.int64())) if quarantined_indices else None
    )

    return admitted_batch, quarantined_batch


class SparkDistributedGateHelper:
    """Helper facilitating Topology T3 distributed gate evaluation with Spark or Ray engines."""

    def __init__(self, gate: AegisGate, snapshot_path: Optional[str] = None) -> None:
        self.gate = gate
        self.snapshot_path = snapshot_path

    def prepare_broadcast_payload(self) -> Dict[str, Any]:
        """Prepare serializable configuration payload to broadcast to Spark executors."""
        qi_cols = [str(q["column"]) for q in self.gate.policy.quasi_identifiers]
        prov = self.gate.policy.provenance
        prov_col = str(prov["column"]) if prov else None
        return {
            "policy_hash": self.gate.policy.policy_hash,
            "k": self.gate.policy.k,
            "qi_columns": qi_cols,
            "provenance_column": prov_col,
            "snapshot_path": self.snapshot_path,
        }

    def evaluate_partition_batches(
        self,
        partition_batches: List[pa.RecordBatch],
    ) -> Tuple[List[Optional[pa.RecordBatch]], List[Optional[pa.RecordBatch]], DriverDecisions]:
        """Evaluate a distributed set of partition batches with driver merge and local filtering."""
        qi_cols = [str(q["column"]) for q in self.gate.policy.quasi_identifiers]
        prov = self.gate.policy.provenance
        prov_col = str(prov["column"]) if prov else None

        # Step 1: Compute summaries per partition (executors)
        summaries: List[PartitionSummary] = []
        for pid, b in enumerate(partition_batches):
            s = compute_partition_summary(
                b,
                qi_columns=qi_cols,
                provenance_column=prov_col,
                partition_id=pid,
            )
            summaries.append(s)

        # Step 2: Merge summaries on driver
        merged_counts, merged_sources, _ = driver_merge_summaries(summaries)

        # Step 3: Driver decides
        decisions = driver_decide(self.gate, merged_counts, merged_sources)

        # Step 4: Apply decisions to partitions (executors)
        admitted_list: List[Optional[pa.RecordBatch]] = []
        quarantined_list: List[Optional[pa.RecordBatch]] = []
        for b in partition_batches:
            adm, quar = apply_driver_decisions_to_batch(b, qi_cols, decisions)
            admitted_list.append(adm)
            quarantined_list.append(quar)

        return admitted_list, quarantined_list, decisions

"""Index verification and inconsistency spooling per AEG-ENF-004.

Recomputes class counts from storage and compares them with Stage 2.
If Stage 2 overcounts any class, those classes are failed closed (spooled)
until the trie is rebuilt.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Sequence

import pyarrow as pa

if TYPE_CHECKING:
    from aegis.gate import AegisGate

logger = logging.getLogger("aegis.verifier")


@dataclass(frozen=True)
class OvercountedClass:
    class_id: str
    trie_count: int
    storage_count: int


@dataclass(frozen=True)
class IndexVerificationReport:
    valid: bool
    watermark: str
    classes_checked: int
    overcounted: Sequence[OvercountedClass]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "watermark": self.watermark,
            "classes_checked": self.classes_checked,
            "overcounted": [
                {
                    "class_id": oc.class_id,
                    "trie_count": oc.trie_count,
                    "storage_count": oc.storage_count,
                }
                for oc in self.overcounted
            ],
        }


def verify_index(gate: AegisGate) -> IndexVerificationReport:
    """Recompute class counts from storage and compare against Stage 2 trie (AEG-ENF-004)."""
    if not gate.is_open or gate.engine is None:
        raise RuntimeError("Gate must be open to verify index")

    qi_cols = [str(qi["column"]) for qi in gate.policy.quasi_identifiers]
    watermark, reader = gate.adapter.open_snapshot(qi_cols)

    # Accumulate storage counts across snapshot batches
    storage_counts: dict[tuple[Any, ...], int] = {}
    for batch in reader:
        if batch.num_rows == 0:
            continue
        # Extract row values
        for r in range(batch.num_rows):
            vals: list[Any] = []
            for col_name in qi_cols:
                v = batch[col_name][r].as_py()
                vals.append(v)
            k = tuple(vals)
            storage_counts[k] = storage_counts.get(k, 0) + 1

    overcounted: list[OvercountedClass] = []
    classes_checked = 0

    # Build evaluation batches to query trie counts for observed classes
    for raw_key, stor_cnt in storage_counts.items():
        classes_checked += 1
        row_dict = {col_name: raw_key[idx] for idx, col_name in enumerate(qi_cols)}
        # Construct single-row batch to query trie via query_class_counts
        b = pa.RecordBatch.from_pylist([row_dict])
        counts_res = gate.engine.query_class_counts(b)
        class_id, trie_count = counts_res[0] if counts_res else ("unknown", 0)

        if trie_count > stor_cnt:
            overcounted.append(
                OvercountedClass(
                    class_id=class_id,
                    trie_count=trie_count,
                    storage_count=stor_cnt,
                )
            )

    # Fail closed (AEG-ENF-004): fail closed affected classes by recording them in gate
    if overcounted:
        logger.error(
            "table=%s event=IndexInconsistency detected overcounts=%d",
            gate.policy.table_name,
            len(overcounted),
        )
        for oc in overcounted:
            gate._failed_closed_classes.add(oc.class_id)

    return IndexVerificationReport(
        valid=len(overcounted) == 0,
        watermark=watermark,
        classes_checked=classes_checked,
        overcounted=overcounted,
    )

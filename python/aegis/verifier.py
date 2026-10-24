"""Index verification and inconsistency spooling per AEG-ENF-004.

Recomputes class counts from storage and compares them bidirectionally with Stage 2.
Verifies that:
1. Every class present in storage matches the Stage 2 count exactly (detecting both
   overcounts and undercounts).
2. No phantom classes exist in Stage 2 with count > 0 that are absent from storage.
If Stage 2 overcounts or phantoms any class, those classes are failed closed (spooled)
until the trie is rebuilt.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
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
class UndercountedClass:
    class_id: str
    trie_count: int
    storage_count: int


@dataclass(frozen=True)
class IndexVerificationReport:
    valid: bool
    watermark: str
    classes_checked: int
    overcounted: Sequence[OvercountedClass]
    undercounted: Sequence[UndercountedClass] = field(default_factory=list)
    phantom_trie_classes: int = 0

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
            "undercounted": [
                {
                    "class_id": uc.class_id,
                    "trie_count": uc.trie_count,
                    "storage_count": uc.storage_count,
                }
                for uc in self.undercounted
            ],
            "phantom_trie_classes": self.phantom_trie_classes,
        }


def verify_index(gate: AegisGate) -> IndexVerificationReport:
    """Recompute class counts from storage and compare bidirectionally against Stage 2 trie (AEG-ENF-004)."""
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
    undercounted: list[UndercountedClass] = []
    classes_checked = 0
    visited_class_ids: set[str] = set()

    # 1. Forward verification: every class observed in storage compared against trie
    for raw_key, stor_cnt in storage_counts.items():
        classes_checked += 1
        row_dict = {col_name: raw_key[idx] for idx, col_name in enumerate(qi_cols)}
        # Construct single-row batch to query trie via query_class_counts
        b = pa.RecordBatch.from_pylist([row_dict])
        counts_res = gate.engine.query_class_counts(b)
        class_id, trie_count = counts_res[0] if counts_res else ("unknown", 0)
        if class_id:
            visited_class_ids.add(class_id)

        if trie_count > stor_cnt:
            overcounted.append(
                OvercountedClass(
                    class_id=class_id,
                    trie_count=trie_count,
                    storage_count=stor_cnt,
                )
            )
        elif trie_count < stor_cnt:
            undercounted.append(
                UndercountedClass(
                    class_id=class_id,
                    trie_count=trie_count,
                    storage_count=stor_cnt,
                )
            )

    # 2. Reverse verification: check for phantom classes in trie absent from storage
    phantom_trie_classes = 0
    exported = gate.engine.export_class_counts()
    for class_id, trie_count in exported:
        if class_id not in visited_class_ids and trie_count > 0:
            phantom_trie_classes += 1
            overcounted.append(
                OvercountedClass(
                    class_id=class_id,
                    trie_count=trie_count,
                    storage_count=0,
                )
            )

    # Fail closed (AEG-ENF-004): fail closed affected classes by recording them in gate
    if overcounted:
        logger.error(
            "table=%s event=IndexInconsistency detected overcounts=%d phantoms=%d",
            gate.policy.table_name,
            len(overcounted),
            phantom_trie_classes,
        )
        for oc in overcounted:
            gate._failed_closed_classes.add(oc.class_id)

    if undercounted:
        logger.warning(
            "table=%s event=IndexInconsistency detected undercounts=%d",
            gate.policy.table_name,
            len(undercounted),
        )

    is_valid = (len(overcounted) == 0 and len(undercounted) == 0 and phantom_trie_classes == 0)

    return IndexVerificationReport(
        valid=is_valid,
        watermark=watermark,
        classes_checked=classes_checked,
        overcounted=overcounted,
        undercounted=undercounted,
        phantom_trie_classes=phantom_trie_classes,
    )

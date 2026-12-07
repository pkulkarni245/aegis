"""Public data models and enums per Section 11 and AEG-API-001."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

import pyarrow as pa


class BatchVerdict(str, Enum):
    """Batch-level admission verdict per AEG-GATE-004."""

    APPROVED = "APPROVED"
    PARTIAL = "PARTIAL"
    QUARANTINED = "QUARANTINED"
    SPOOLED = "SPOOLED"


class RowVerdict(str, Enum):
    """Row-level admission verdict per AEG-GATE-004."""

    ADMITTED = "ADMITTED"
    QUARANTINED = "QUARANTINED"
    SPOOLED = "SPOOLED"


class ReasonCode(str, Enum):
    """Failure reason code per AEG-GATE-004 and LLR-GATE-001..002."""

    NONE = "NONE"
    BELOW_K = "BELOW_K"
    MISSING_ANCHOR = "MISSING_ANCHOR"
    INVALID_VALUE = "INVALID_VALUE"
    OUT_OF_DOMAIN = "OUT_OF_DOMAIN"
    PROVENANCE = "PROVENANCE"
    BURST = "BURST"
    ALL_OR_NOTHING = "ALL_OR_NOTHING"
    MEMORY_PRESSURE = "MEMORY_PRESSURE"
    DEGRADED_MODE = "DEGRADED_MODE"
    INDEX_INCONSISTENCY = "INDEX_INCONSISTENCY"
    ENGINE_FAULT = "ENGINE_FAULT"
    BELOW_L = "BELOW_L"


class ArrowStringSequence(Sequence[str]):
    """Zero-copy sequence wrapping a PyArrow string or dictionary array."""

    def __init__(self, array: pa.Array) -> None:
        self._array = array

    def __len__(self) -> int:
        return len(self._array)

    def __getitem__(self, idx: Any) -> Any:
        item = self._array[idx]
        if isinstance(item, pa.Scalar):
            val = item.as_py()
            return str(val) if val is not None else ""
        return ArrowStringSequence(item)

    def to_pylist(self) -> list[str]:
        return self._array.to_pylist()  # type: ignore[no-any-return]

    @property
    def array(self) -> pa.Array:
        return self._array


@dataclass(frozen=True)
class AdmissionResult:
    """Result returned by AegisGate.admit() per AEG-API-001."""

    batch_id: str
    verdict: BatchVerdict
    total_records: int
    admitted_count: int
    quarantined_count: int
    spooled_count: int
    watermark: str
    row_verdicts: Sequence[str]
    row_reasons: Sequence[str]
    counts: Mapping[str, int]
    elapsed_seconds: float
    latency_microseconds: float = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "latency_microseconds", self.elapsed_seconds * 1_000_000.0)
        if isinstance(self.row_verdicts, pa.Array):
            object.__setattr__(self, "row_verdicts", ArrowStringSequence(self.row_verdicts))
        if isinstance(self.row_reasons, pa.Array):
            object.__setattr__(self, "row_reasons", ArrowStringSequence(self.row_reasons))

"""Storage adapter contract per Section 10.1 (AEG-ADP-001)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator, Mapping, Optional, Sequence

import pyarrow as pa

from aegis.exceptions import CapabilityNotSupportedError


@dataclass(frozen=True)
class Capabilities:
    atomic_multi_table: bool
    change_feed: bool
    stage1_bounds: bool
    deletes: bool
    permission_check: bool
    row_counts: bool
    batch_id_column: bool  # protected table carries _aegis_batch_id


@dataclass(frozen=True)
class ChangeSet:
    watermark: str
    inserted: Optional[pa.RecordBatch]
    deleted: Optional[pa.RecordBatch]
    foreign: bool


@dataclass(frozen=True)
class CommitResult:
    new_watermark: str
    admitted_rows: int
    quarantined_rows: int
    released_rows: int
    already_committed: bool  # batch_id seen before; nothing written this time


@dataclass(frozen=True)
class Stage1Bounds:
    watermark: str
    table: pa.Table
    coverage_ok: bool


AUDIT_COLUMNS: frozenset[str] = frozenset(
    {
        "_aegis_row_id",
        "_aegis_batch_id",
        "_aegis_policy_hash",
        "_aegis_reason",
        "_aegis_quarantined_at",
        "_aegis_class_id",
        "_aegis_state",
        "_aegis_released_at",
        "_aegis_release_batch_id",
        "_aegis_raw_vault",
        "_aegis_policy_epoch",
    }
)


@dataclass(frozen=True)
class QuarantineFilter:
    policy_hash: Optional[str] = None
    state: Optional[str] = "QUARANTINED"
    reason: Optional[str] = "BELOW_K"
    class_ids: Optional[Sequence[str]] = None
    limit: Optional[int] = None


@dataclass(frozen=True)
class EnforcementReport:
    scope: str
    foreign_writers_detected: bool = False
    details: Optional[Mapping[str, object]] = None


class StorageAdapter(ABC):
    """Abstract base class for all Aegis storage adapters."""

    @abstractmethod
    def connect(self) -> None:
        """Establish connection or open storage resources."""

    @abstractmethod
    def close(self) -> None:
        """Close connection or release storage resources."""

    def prepare(self) -> None:
        """Prepare tables, schemas, or metadata required by the adapter."""
        pass

    def __enter__(self) -> StorageAdapter:
        self.connect()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @abstractmethod
    def capabilities(self) -> Capabilities:
        """Return capabilities supported by this adapter."""

    @abstractmethod
    def describe_schema(self) -> pa.Schema:
        """Return Arrow schema of the protected table."""

    @abstractmethod
    def sample(self, rows: int, seed: int) -> pa.Table:
        """Return a deterministic sample of rows from the protected table."""

    @abstractmethod
    def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]:
        """Open a point-in-time reader pinned to the returned watermark."""

    @abstractmethod
    def current_watermark(self) -> str:
        """Return the current storage watermark."""

    @abstractmethod
    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        """Commit admitted and quarantined records atomically or sequentially."""

    @abstractmethod
    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
        """Read rows from the quarantine table matching the specified filter."""

    def delete_quarantined(self, row_ids: Sequence[str], batch_id: str = "erasure") -> int:
        """Physically erase quarantined rows by row ID (AEG-QUA-008)."""
        return 0

    # Optional capabilities: raise CapabilityNotSupportedError when not supported.
    def stream_changes(self, since: str, columns: Sequence[str]) -> Iterator[ChangeSet]:
        """Stream insert/delete changes since the given watermark."""
        raise CapabilityNotSupportedError("stream_changes is not supported")

    def stage1_bounds(self, columns: Sequence[str]) -> Stage1Bounds:
        """Return Stage 1 bounds for requested columns."""
        raise CapabilityNotSupportedError("stage1_bounds is not supported")

    def delete(self, rows: pa.Table, batch_id: str) -> CommitResult:
        """Delete matching rows from the protected table."""
        raise CapabilityNotSupportedError("delete is not supported")

    def read_new_rows(self, since_value: object, column: str) -> pa.Table:
        """Read newly arrived rows since a given watermark value (M5 monitoring)."""
        raise CapabilityNotSupportedError("read_new_rows is not supported")

    def check_enforcement(self) -> EnforcementReport:
        """Check enforcement boundary and permissions."""
        raise CapabilityNotSupportedError("check_enforcement is not supported")

    def active_policy_metadata(self) -> tuple[Optional[str], int]:
        """Return (active_policy_hash, active_policy_epoch) persisted in storage metadata."""
        return None, 1

    def set_active_policy_metadata(self, policy_hash: str, epoch: int) -> None:
        """Persist active policy hash and epoch in storage metadata for CAS coordination."""
        pass

    def replace_protected_table(
        self,
        new_table: pa.Table,
        policy_hash: str,
        epoch: int,
        batch_id: str,
    ) -> str:
        """Atomically replace protected table contents during PURE_COARSENING migration."""
        raise CapabilityNotSupportedError("replace_protected_table is not supported")

    def update_quarantine_rows(
        self,
        updated_batch: pa.RecordBatch,
        new_policy_hash: str,
        batch_id: str,
    ) -> int:
        """Update generalized QI columns & policy_hash on remaining quarantined rows in-place,
        strictly preserving original _aegis_row_id and _aegis_quarantined_at."""
        raise CapabilityNotSupportedError("update_quarantine_rows is not supported")

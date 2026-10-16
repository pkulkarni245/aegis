"""Storage adapters for Aegis."""

from __future__ import annotations

from aegis.adapters.base import (
    Capabilities,
    ChangeSet,
    CommitResult,
    EnforcementReport,
    QuarantineFilter,
    Stage1Bounds,
    StorageAdapter,
)
from aegis.adapters.memory import MemoryAdapter

__all__ = [
    "Capabilities",
    "ChangeSet",
    "CommitResult",
    "EnforcementReport",
    "MemoryAdapter",
    "QuarantineFilter",
    "Stage1Bounds",
    "StorageAdapter",
]

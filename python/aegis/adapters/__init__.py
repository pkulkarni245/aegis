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
from aegis.adapters.delta import DeltaAdapter
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.adapters.iceberg import IcebergAdapter
from aegis.adapters.memory import MemoryAdapter
from aegis.adapters.oracle import OracleAdapter
from aegis.adapters.two_phase import TwoPhaseAdapter

__all__ = [
    "Capabilities",
    "ChangeSet",
    "CommitResult",
    "DeltaAdapter",
    "DuckDBAdapter",
    "EnforcementReport",
    "IcebergAdapter",
    "MemoryAdapter",
    "OracleAdapter",
    "QuarantineFilter",
    "Stage1Bounds",
    "StorageAdapter",
    "TwoPhaseAdapter",
]

"""Aegis: Real-time k-anonymity gate preventing privacy drift."""

from __future__ import annotations

from aegis.entity import hash_entity_token
from aegis.erosion import ErosionEvent
from aegis.exceptions import (
    AegisError,
    BatchRejectedError,
    CapabilityNotSupportedError,
    CommitConflictError,
    CommitFailedError,
    ConfigurationError,
    EnforcementPointError,
    EnforcementPointWarning,
    EngineFaultError,
    IndexInconsistencyError,
    MemoryPressureAlert,
    PolicyValidationError,
    ProfilerError,
    SchemaMismatchError,
    ScrubVerificationError,
    SnapshotCorruptError,
    SnapshotError,
    SnapshotFormatError,
    SnapshotPolicyMismatchError,
    SpoolError,
    SpoolFullError,
    StalePolicyEpochError,
    UnclassifiedColumnError,
    UnregisteredQuasiIdentifierAlert,
)
from aegis.gate import AegisGate
from aegis.hydrator import Hydrator
from aegis.identifiers import verify_identifiers
from aegis.keys import (
    decode_key,
    load_audit_key,
    load_spool_key,
    load_vault_key,
    load_vault_keyring,
)
from aegis.ledger import AuditLedger, verify_ledger
from aegis.logging import AegisLogFormatter, configure_logging
from aegis.metrics import AegisMetricsCollector, register_collector
from aegis.models import AdmissionResult, BatchVerdict, ReasonCode, RowVerdict
from aegis.policy import Policy
from aegis.profiler import ProfileResult, profile
from aegis.reconciler import Reconciler
from aegis.snapshotter import Snapshotter
from aegis.verifier import verify_index

__version__ = "0.3.0"
__all__ = [
    "__version__",
    "hash_entity_token",
    "verify_identifiers",
    "decode_key",
    "load_spool_key",
    "load_audit_key",
    "load_vault_key",
    "load_vault_keyring",
    "AegisGate",
    "AuditLedger",
    "ErosionEvent",
    "Hydrator",
    "verify_index",
    "verify_ledger",
    "Policy",
    "Reconciler",
    "Snapshotter",
    "AegisLogFormatter",
    "configure_logging",
    "AegisMetricsCollector",
    "register_collector",
    "profile",
    "ProfileResult",
    "AdmissionResult",
    "BatchVerdict",
    "RowVerdict",
    "ReasonCode",
    "AegisError",
    "PolicyValidationError",
    "ProfilerError",
    "SchemaMismatchError",
    "UnregisteredQuasiIdentifierAlert",
    "MemoryPressureAlert",
    "UnclassifiedColumnError",
    "ScrubVerificationError",
    "BatchRejectedError",
    "IndexInconsistencyError",
    "SnapshotError",
    "SnapshotFormatError",
    "SnapshotCorruptError",
    "SnapshotPolicyMismatchError",
    "SpoolError",
    "SpoolFullError",
    "ConfigurationError",
    "EngineFaultError",
    "CommitConflictError",
    "StalePolicyEpochError",
    "CommitFailedError",
    "CapabilityNotSupportedError",
    "EnforcementPointError",
    "EnforcementPointWarning",
]

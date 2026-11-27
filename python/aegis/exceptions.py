"""Aegis exception hierarchy per Section 14."""

from __future__ import annotations


class AegisError(Exception):
    """Base class for all Aegis exceptions."""


class PolicyValidationError(AegisError):
    """Raised when policy JSON Schema or semantic validation fails."""

    def __init__(self, errors: list[str]) -> None:
        super().__init__(f"Policy validation failed: {len(errors)} error(s)")
        self.errors = errors


class SchemaMismatchError(AegisError):
    """Raised when table schema does not match declared policy quasi-identifiers or entity key."""

    def __init__(self, column: str, detail: str) -> None:
        super().__init__(f"Schema mismatch on column '{column}': {detail}")
        self.column = column
        self.detail = detail


class UnregisteredQuasiIdentifierAlert(AegisError):
    """Alert attached as __cause__ when unclassified column resembles a demographic QI."""


class MemoryPressureAlert(AegisError):
    """Alert raised when memory ceiling is exceeded and trie becomes saturated."""


class UnclassifiedColumnError(AegisError):
    """Raised in ENFORCE mode when table contains columns not classified in policy."""

    def __init__(self, columns: list[str], demographic_hint: bool = False) -> None:
        super().__init__(f"Unclassified column(s): {columns}")
        self.columns = columns
        self.demographic_hint = demographic_hint


class ScrubVerificationError(AegisError):
    """Raised when identifier scrub checks fail (direct PII patterns or token format mismatch)."""

    def __init__(self, failures: list[tuple[str, str, int]]) -> None:
        first_detail = ""
        if failures:
            first_detail = f": {failures[0][0]} failed {failures[0][1]} (count: {failures[0][2]})"
        super().__init__(f"Scrub verification failed with {len(failures)} issue(s){first_detail}")
        self.failures = failures
        if failures:
            self.column = failures[0][0]
            self.check = failures[0][1]
            self.count = failures[0][2]
        else:
            self.column = ""
            self.check = ""
            self.count = 0


class BatchRejectedError(AegisError):
    """Raised when ALL_OR_NOTHING transaction mode rejects a batch due to below-k rows."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__(f"Batch rejected: {reasons}")
        self.reasons = reasons


class IndexInconsistencyError(AegisError):
    """Raised when Stage 1 and Stage 2 cross-check reports an index inconsistency."""

    def __init__(self, class_count: int) -> None:
        super().__init__(f"Index inconsistency on {class_count} class(es)")
        self.class_count = class_count


class SnapshotError(AegisError):
    """Base exception for snapshot recovery errors."""


class SnapshotFormatError(SnapshotError):
    """Raised when snapshot header magic or format version is invalid."""


class SnapshotCorruptError(SnapshotError):
    """Raised when snapshot SHA-256 payload checksum verification fails."""


class SnapshotPolicyMismatchError(SnapshotError):
    """Raised when snapshot schema signature does not match active policy."""


class SpoolError(AegisError):
    """Base exception for emergency spool errors."""


class SpoolFullError(SpoolError):
    """Raised when spool disk capacity limit is reached."""


class ConfigurationError(AegisError):
    """Raised when mandatory cryptographic key or configuration is missing."""


class EngineFaultError(AegisError):
    """Raised when an internal error or caught panic occurs in the Rust core."""


class CommitConflictError(AegisError):
    """Raised by storage adapters when expected watermark does not match current storage version."""


class StalePolicyEpochError(CommitConflictError):
    """Raised when a gate replica attempts to commit under a stale policy hash or epoch."""


class ProfilerError(AegisError):
    """Raised when dataset profiling or quarantine-rate estimation fails (fail-closed)."""


class CommitFailedError(AegisError):
    """Raised when storage adapter commit fails and emergency spooling also fails."""


class CapabilityNotSupportedError(AegisError):
    """Raised when an optional storage adapter capability is invoked but not supported."""


class EnforcementPointError(AegisError):
    """Raised when enforcement boundary requirements are violated."""


class EnforcementPointWarning(UserWarning):
    """Warning category for non-fatal enforcement observations."""

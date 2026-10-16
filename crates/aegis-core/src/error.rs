//! Error types for Aegis Core.

use thiserror::Error;

/// Core error enumeration for Aegis engine operations.
#[derive(Debug, Error, Clone, PartialEq)]
pub enum CoreError {
    #[error("Policy validation failed: {0:?}")]
    PolicyInvalid(Vec<String>),

    #[error("Schema mismatch on column '{column}': {detail}")]
    SchemaMismatch { column: String, detail: String },

    #[error("Invalid value: {0}")]
    InvalidValue(String),

    #[error("Out of domain: {0}")]
    OutOfDomain(String),

    #[error("Unclassified column(s): {columns:?} (demographic_hint: {demographic_hint})")]
    UnclassifiedColumn {
        columns: Vec<String>,
        demographic_hint: bool,
    },

    #[error("Scrub verification failed: {failures:?}")]
    ScrubVerification {
        failures: Vec<(String, String, usize)>,
    },

    #[error("Batch rejected: {reasons:?}")]
    BatchRejected { reasons: Vec<String> },

    #[error("Needs reevaluation due to intervening decrements")]
    NeedsReevaluation,

    #[error("Memory ceiling exceeded; memory pressure active")]
    MemoryPressure,

    #[error("Index inconsistency detected: {class_count} classes inconsistent")]
    IndexInconsistency { class_count: usize },

    #[error("Snapshot format error: {0}")]
    SnapshotFormat(String),

    #[error("Snapshot corrupt: {0}")]
    SnapshotCorrupt(String),

    #[error("Snapshot policy mismatch: {0}")]
    SnapshotPolicyMismatch(String),

    #[error("Spool capacity exceeded: {0}")]
    SpoolFull(String),

    #[error("Spool crypto error: {0}")]
    SpoolCrypto(String),

    #[error("Missing required key: {name}")]
    KeyMissing { name: String },

    #[error("Internal engine error: {0}")]
    Internal(String),
}

impl CoreError {
    pub fn schema_mismatch(column: impl Into<String>, detail: impl Into<String>) -> Self {
        Self::SchemaMismatch {
            column: column.into(),
            detail: detail.into(),
        }
    }
}

impl From<std::io::Error> for CoreError {
    fn from(e: std::io::Error) -> Self {
        Self::Internal(e.to_string())
    }
}

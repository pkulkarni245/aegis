//! Aegis core library.

#![forbid(unsafe_code)]

pub mod error;
pub mod generalize;
pub mod identifiers;
pub mod ingest;
pub mod normalize;
pub mod policy;
pub mod value;

pub use error::CoreError;
pub use generalize::generalize_value;
pub use identifiers::{
    check_token_format, is_card, is_email, is_phone, is_ssn, ColumnScrubVerifier,
    IdentifierVerifier, RawPatternCheck,
};
pub use ingest::{ingest_array_column, ingest_record_batch, IngestedBatch};
pub use normalize::{normalize_string, normalize_value};
pub use policy::{
    compute_policy_hash, compute_schema_signature, parse_and_validate_policy,
    validate_policy_semantics, Policy, QiType, SubjectModel,
};
pub use value::{OrderedF64, OrderingKey, Value};

pub fn core_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

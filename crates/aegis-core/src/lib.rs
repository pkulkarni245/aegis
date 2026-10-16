//! Aegis core library.

#![forbid(unsafe_code)]

pub mod error;
pub mod policy;

pub use error::CoreError;
pub use policy::{
    compute_policy_hash, compute_schema_signature, parse_and_validate_policy,
    validate_policy_semantics, Policy, QiType, SubjectModel,
};

pub fn core_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

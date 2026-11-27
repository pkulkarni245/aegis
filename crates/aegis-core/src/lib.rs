//! Aegis core library.

#![forbid(unsafe_code)]

pub mod build;
pub mod class_key;
pub mod dictionary;
pub mod engine;
pub mod entity;
pub mod error;
pub mod gate;
pub mod generalize;
#[cfg(feature = "bench-baseline")]
pub mod hashed_baseline;
pub mod identifiers;
pub mod ingest;
pub mod normalize;
pub mod output;
pub mod policy;
pub mod stage1;
pub mod trie;
pub mod value;
pub mod vault;

#[cfg(feature = "bench-baseline")]
pub use hashed_baseline::{HashedBaseline, PackedKey};
pub use stage1::{
    morton_decode, morton_encode, morton_encode_1d, morton_encode_2d, morton_encode_3d,
    CliqueIntervalIndex, CliqueStats, DimensionDomain, Stage1Index, UnitBounds, UnitBox,
};
pub use trie::{Node, Trie, Watermark};

pub use build::{compute_level_order, replay_changes, BaselineReport, Stage2Builder};
pub use class_key::{
    compute_class_id, compute_class_id_from_b64, encode_canonical_class_bytes,
    encode_value_canonical, load_audit_key, ClassKey, TAG_BOOL, TAG_DATE, TAG_DECIMAL, TAG_FLOAT,
    TAG_INT, TAG_NULL, TAG_STR, TAG_TIMESTAMP,
};
pub use dictionary::{
    is_provisional, remap_code, BatchProvisionalDict, Dictionary, PROVISIONAL_CODE_BASE,
};
pub use engine::{
    EngineCore, EngineMetrics, EngineState, QuarantineIndex, QuarantinedClass, SnapshotBody,
    SnapshotHeader, SpoolHeader,
};
pub use entity::{hash_entity_bytes, hash_entity_token, EntityBookkeeper};
pub use error::CoreError;
pub use gate::{
    evaluate_batch, matches_demographic_pattern, validate_batch_id, ClassDelta, EvalOptions,
    EvaluationCounts, EvaluationPlan, ExecutionPath, GateEvaluator, NovelValue, QuarantineDelta,
    RowReason, RowVerdict, StageStats,
};
pub use generalize::{
    check_policy_transition, generalize_value, transform_batch_qis, PolicyTransitionReport,
    QiTransitionReport, TransitionKind,
};
pub use identifiers::{
    check_token_format, is_card, is_email, is_phone, is_ssn, ColumnScrubVerifier,
    IdentifierVerifier, RawPatternCheck,
};
pub use ingest::{ingest_array_column, ingest_record_batch, IngestedBatch};
pub use normalize::{normalize_string, normalize_value};
pub use output::{
    build_output_batches, build_output_batches_with_vault, values_to_arrow_array, OutputBatches,
};
pub use policy::{
    compute_policy_hash, compute_schema_signature, parse_and_validate_policy,
    validate_policy_semantics, Policy, QiType, SubjectModel,
};
pub use value::{OrderedF64, OrderingKey, Value};

pub fn core_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

use arrow_array::cast::AsArray;
use arrow_array::RecordBatch;
use arrow_schema::DataType;
use hashbrown::HashMap;
use rand::Rng;
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;
use std::time::Instant;

use crate::class_key::ClassKey;
use crate::dictionary::{is_provisional, BatchProvisionalDict, Dictionary};
use crate::entity::extract_entity_token;
use crate::error::CoreError;
use crate::generalize::generalize_value;
use crate::identifiers::IdentifierVerifier;
use crate::ingest::ingest_array_column;
use crate::normalize::normalize_value;
use crate::output::build_output_batches_with_vault;
use crate::policy::{OperatingMode, Policy, QiType, SubjectModel};
use crate::stage1::Stage1Index;
use crate::trie::Trie;
use crate::value::Value;
use crate::vault::VaultContext;

/// Row-level admission verdict per AEG-GATE-004.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[repr(u8)]
pub enum RowVerdict {
    Admitted = 1,
    Quarantined = 2,
    Spooled = 3,
}

impl RowVerdict {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::Admitted => "ADMITTED",
            Self::Quarantined => "QUARANTINED",
            Self::Spooled => "SPOOLED",
        }
    }

    pub fn from_u8(v: u8) -> Option<Self> {
        match v {
            1 => Some(Self::Admitted),
            2 => Some(Self::Quarantined),
            3 => Some(Self::Spooled),
            _ => None,
        }
    }
}

/// Row-level failure reason code per AEG-GATE-004 and LLR-GATE-001..002.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[repr(u8)]
pub enum RowReason {
    None = 0,
    BelowK = 1,
    MissingAnchor = 2,
    InvalidValue = 3,
    OutOfDomain = 4,
    Provenance = 5,
    Burst = 6,
    AllOrNothing = 7,
    MemoryPressure = 8,
    DegradedMode = 9,
    IndexInconsistency = 10,
    EngineFault = 11,
    BelowL = 12,
}

impl RowReason {
    pub fn as_str(&self) -> &'static str {
        match self {
            Self::None => "",
            Self::BelowK => "BELOW_K",
            Self::MissingAnchor => "MISSING_ANCHOR",
            Self::InvalidValue => "INVALID_VALUE",
            Self::OutOfDomain => "OUT_OF_DOMAIN",
            Self::Provenance => "PROVENANCE",
            Self::Burst => "BURST",
            Self::AllOrNothing => "ALL_OR_NOTHING",
            Self::MemoryPressure => "MEMORY_PRESSURE",
            Self::DegradedMode => "DEGRADED_MODE",
            Self::IndexInconsistency => "INDEX_INCONSISTENCY",
            Self::EngineFault => "ENGINE_FAULT",
            Self::BelowL => "BELOW_L",
        }
    }

    pub fn from_u8(v: u8) -> Option<Self> {
        match v {
            0 => Some(Self::None),
            1 => Some(Self::BelowK),
            2 => Some(Self::MissingAnchor),
            3 => Some(Self::InvalidValue),
            4 => Some(Self::OutOfDomain),
            5 => Some(Self::Provenance),
            6 => Some(Self::Burst),
            7 => Some(Self::AllOrNothing),
            8 => Some(Self::MemoryPressure),
            9 => Some(Self::DegradedMode),
            10 => Some(Self::IndexInconsistency),
            11 => Some(Self::EngineFault),
            12 => Some(Self::BelowL),
            _ => None,
        }
    }
}

/// Evaluation execution path selection per LLR-GATE-005.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum ExecutionPath {
    Auto,
    Small,
    Large,
}

/// Gate evaluation options passed to `evaluate` per LLR-GATE-002..005.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EvalOptions {
    /// Add `_aegis_batch_id` column to admitted/quarantined RecordBatches.
    pub batch_id_column: bool,
    /// Execution path: Auto, Small (sort & scan), or Large (hash aggregation).
    pub path: ExecutionPath,
    /// Crossover row count between small and large paths in Auto mode (default 256).
    pub small_batch_max_rows: usize,
    /// True when running during a reconciler release evaluation.
    pub release: bool,
}

impl Default for EvalOptions {
    fn default() -> Self {
        Self {
            batch_id_column: false,
            path: ExecutionPath::Auto,
            small_batch_max_rows: 256,
            release: false,
        }
    }
}

/// Aggregated counts by verdict and reason per LLR-GATE-002.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct EvaluationCounts {
    pub total: usize,
    pub admitted: usize,
    pub quarantined: usize,
    pub spooled: usize,
    pub below_k: usize,
    pub missing_anchor: usize,
    pub invalid_value: usize,
    pub out_of_domain: usize,
    pub provenance: usize,
    pub burst: usize,
    pub all_or_nothing: usize,
    pub memory_pressure: usize,
    pub degraded_mode: usize,
    pub index_inconsistency: usize,
    pub engine_fault: usize,
    pub below_l: usize,
}

impl EvaluationCounts {
    pub fn to_map(&self) -> HashMap<String, usize> {
        let mut m = HashMap::new();
        m.insert("total".to_string(), self.total);
        m.insert("admitted".to_string(), self.admitted);
        m.insert("quarantined".to_string(), self.quarantined);
        m.insert("spooled".to_string(), self.spooled);
        m.insert("below_k".to_string(), self.below_k);
        m.insert("missing_anchor".to_string(), self.missing_anchor);
        m.insert("invalid_value".to_string(), self.invalid_value);
        m.insert("out_of_domain".to_string(), self.out_of_domain);
        m.insert("provenance".to_string(), self.provenance);
        m.insert("burst".to_string(), self.burst);
        m.insert("all_or_nothing".to_string(), self.all_or_nothing);
        m.insert("memory_pressure".to_string(), self.memory_pressure);
        m.insert("degraded_mode".to_string(), self.degraded_mode);
        m.insert("index_inconsistency".to_string(), self.index_inconsistency);
        m.insert("engine_fault".to_string(), self.engine_fault);
        m.insert("below_l".to_string(), self.below_l);
        m
    }
}

/// Decision stage statistics per LLR-GATE-002.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct StageStats {
    pub short_circuit: usize,
    pub stage1_evaluated: usize,
    pub stage1_void: usize,
    pub stage2_lookups: usize,
    pub cross_checks: usize,
    pub cross_check_failures: usize,
}

impl StageStats {
    pub fn to_map(&self) -> HashMap<String, usize> {
        let mut m = HashMap::new();
        m.insert("short_circuit".to_string(), self.short_circuit);
        m.insert("stage1_evaluated".to_string(), self.stage1_evaluated);
        m.insert("stage1_void".to_string(), self.stage1_void);
        m.insert("stage2_lookups".to_string(), self.stage2_lookups);
        m.insert("cross_checks".to_string(), self.cross_checks);
        m.insert(
            "cross_check_failures".to_string(),
            self.cross_check_failures,
        );
        m
    }
}

/// Novel value with provisional code per dimension in a class key (LLR-GATE-002).
#[derive(Debug, Clone, PartialEq)]
pub struct NovelValue {
    pub dimension: usize,
    pub provisional_code: u32,
    pub value: Value,
}

/// Class delta recording novel values and counts for commit application (LLR-GATE-002).
#[derive(Debug, Clone, PartialEq)]
pub struct ClassDelta {
    pub class_key: ClassKey,
    pub novel_values: Vec<NovelValue>,
    pub row_count: u32,
    pub entity_counts: SmallVec<[(u128, u32); 4]>,
    pub sources: Vec<String>,
    pub sensitive_counts: Vec<(Value, u32)>,
}

/// Quarantined class delta recording BELOW_K classes for reconciliation (LLR-GATE-002).
#[derive(Debug, Clone, PartialEq)]
pub struct QuarantineDelta {
    pub class_key: ClassKey,
    pub novel_values: Vec<NovelValue>,
    pub rows: u32,
    pub entities: SmallVec<[u128; 4]>,
    pub row_ids: Vec<String>,
}

/// Full evaluation plan produced by the gate per LLR-GATE-002.
#[derive(Debug, Clone, PartialEq)]
pub struct EvaluationPlan {
    pub batch_id: String,
    pub policy_hash: String,
    pub base_seq: u64,
    pub base_watermark: String,
    pub verdict: String,
    pub row_verdict: Vec<u8>,
    pub row_reason: Vec<u8>,
    pub admitted: Option<RecordBatch>,
    pub quarantined: Option<RecordBatch>,
    pub spooled: Option<RecordBatch>,
    pub deltas: Vec<ClassDelta>,
    pub quarantine_deltas: Vec<QuarantineDelta>,
    pub counts: EvaluationCounts,
    pub stage_stats: StageStats,
    pub elapsed_seconds: f64,
    pub unclassified_columns: Vec<String>,
    pub burst_batch_sources: hashbrown::HashMap<String, usize>,
}

/// Validates batch identifier per Section 9.3:
/// non-empty, <= 200 chars, matching `[A-Za-z0-9._:#-]`.
pub fn validate_batch_id(batch_id: &str) -> Result<(), CoreError> {
    if batch_id.is_empty() || batch_id.len() > 200 {
        return Err(CoreError::InvalidValue(
            "batch_id must be non-empty and <= 200 characters".to_string(),
        ));
    }
    for b in batch_id.bytes() {
        if !(b.is_ascii_alphanumeric()
            || b == b'.'
            || b == b'_'
            || b == b':'
            || b == b'#'
            || b == b'-')
        {
            return Err(CoreError::InvalidValue(format!(
                "batch_id contains invalid character: '{}'",
                b as char
            )));
        }
    }
    Ok(())
}

/// Checks whether a column name resembles a demographic quasi-identifier pattern
/// per LLR-PRO-002 and AEG-SCH-002.
pub fn matches_demographic_pattern(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    const PATTERNS: &[&str] = &[
        "birth",
        "dob",
        "gender",
        "race",
        "ethnic",
        "zip",
        "postal",
        "postcode",
        "marital",
        "occupation",
        "education",
    ];
    for &pat in PATTERNS {
        if lower.contains(pat) {
            return true;
        }
    }
    // For short words "age" and "sex", match as word/token boundaries
    for part in lower.split(|c: char| !c.is_alphanumeric()) {
        if part == "age" || part == "sex" {
            return true;
        }
    }
    false
}

/// Gate evaluator executing normative decision procedure Steps A through G (Section 4.5).
pub struct GateEvaluator<'a> {
    pub policy: &'a Policy,
    pub policy_hash: &'a str,
    pub dictionaries: &'a [Dictionary],
    pub trie: &'a Trie,
    pub stage1: Option<&'a Stage1Index>,
    pub base_seq: u64,
    pub base_watermark: &'a str,
    pub degraded: bool,
    pub audit_key: Option<&'a [u8]>,
    pub provenance_sources: Option<&'a hashbrown::HashMap<ClassKey, hashbrown::HashSet<String>>>,
    pub burst_history: Option<&'a hashbrown::HashMap<String, Vec<(f64, usize)>>>,
    pub vault_ctx: Option<VaultContext<'a>>,
    pub sensitive_dict: Option<&'a Dictionary>,
}

impl<'a> GateEvaluator<'a> {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        policy: &'a Policy,
        policy_hash: &'a str,
        dictionaries: &'a [Dictionary],
        trie: &'a Trie,
        stage1: Option<&'a Stage1Index>,
        base_seq: u64,
        base_watermark: &'a str,
        degraded: bool,
        audit_key: Option<&'a [u8]>,
    ) -> Self {
        Self {
            policy,
            policy_hash,
            dictionaries,
            trie,
            stage1,
            base_seq,
            base_watermark,
            degraded,
            audit_key,
            provenance_sources: None,
            burst_history: None,
            vault_ctx: None,
            sensitive_dict: None,
        }
    }

    pub fn with_vault_ctx(mut self, vault_ctx: Option<VaultContext<'a>>) -> Self {
        self.vault_ctx = vault_ctx;
        self
    }

    pub fn with_sensitive_dict(mut self, sensitive_dict: Option<&'a Dictionary>) -> Self {
        self.sensitive_dict = sensitive_dict;
        self
    }

    pub fn with_provenance_sources(
        mut self,
        sources: Option<&'a hashbrown::HashMap<ClassKey, hashbrown::HashSet<String>>>,
    ) -> Self {
        self.provenance_sources = sources;
        self
    }

    pub fn with_burst_history(
        mut self,
        history: Option<&'a hashbrown::HashMap<String, Vec<(f64, usize)>>>,
    ) -> Self {
        self.burst_history = history;
        self
    }

    /// Evaluates a RecordBatch through Steps A to G.
    pub fn evaluate(
        &self,
        batch: &RecordBatch,
        batch_id: &str,
        options: &EvalOptions,
    ) -> Result<EvaluationPlan, CoreError> {
        let start_time = Instant::now();

        // -------------------------------------------------------------
        // Step A: Batch checks
        // -------------------------------------------------------------
        validate_batch_id(batch_id)?;

        let schema = batch.schema();

        // A.1: Check missing QI columns (AEG-SCH-001)
        for qi in &self.policy.quasi_identifiers {
            if schema.index_of(&qi.column).is_err() {
                return Err(CoreError::schema_mismatch(
                    &qi.column,
                    "Missing quasi-identifier column in batch schema",
                ));
            }
        }

        // A.2: Check missing entity key column (when subject_model == ENTITY)
        if self.policy.subject_model == SubjectModel::Entity {
            if let Some(ek) = &self.policy.entity_key {
                if schema.index_of(ek).is_err() {
                    return Err(CoreError::schema_mismatch(
                        ek,
                        "Missing entity key column in batch schema",
                    ));
                }
            }
        }

        // A.3: Check unclassified columns (AEG-SCH-002, AEG-POL-009)
        let mut classified_cols = std::collections::HashSet::new();
        for qi in &self.policy.quasi_identifiers {
            classified_cols.insert(qi.column.as_str());
        }
        for id in &self.policy.identifiers {
            classified_cols.insert(id.column.as_str());
        }
        for op in &self.policy.operational_columns {
            classified_cols.insert(op.as_str());
        }
        for sens in &self.policy.sensitive_columns {
            classified_cols.insert(sens.as_str());
        }
        if let Some(ek) = &self.policy.entity_key {
            classified_cols.insert(ek.as_str());
        }
        classified_cols.insert("_aegis_batch_id");

        let mut unclassified = Vec::new();
        let mut has_demographic_hint = false;

        for field in schema.fields() {
            let col_name = field.name().as_str();
            if !classified_cols.contains(col_name) {
                unclassified.push(col_name.to_string());
                if matches_demographic_pattern(col_name) {
                    has_demographic_hint = true;
                }
            }
        }

        if !unclassified.is_empty() && self.policy.mode == OperatingMode::Enforce {
            return Err(CoreError::UnclassifiedColumn {
                columns: unclassified,
                demographic_hint: has_demographic_hint,
            });
        }

        // A.4: Check identifier scrub verification (AEG-PII)
        let verifier = IdentifierVerifier::compile(self.policy)?;
        let failures = verifier.verify_batch(batch, self.policy.mode == OperatingMode::Enforce)?;
        if !failures.is_empty() && self.policy.mode == OperatingMode::Enforce {
            return Err(CoreError::ScrubVerification { failures });
        }

        let num_rows = batch.num_rows();
        if num_rows == 0 {
            let elapsed = start_time.elapsed().as_secs_f64();
            return Ok(EvaluationPlan {
                batch_id: batch_id.to_string(),
                policy_hash: self.policy_hash.to_string(),
                base_seq: self.base_seq,
                base_watermark: self.base_watermark.to_string(),
                verdict: "APPROVED".to_string(),
                row_verdict: Vec::new(),
                row_reason: Vec::new(),
                admitted: None,
                quarantined: None,
                spooled: None,
                deltas: Vec::new(),
                quarantine_deltas: Vec::new(),
                counts: EvaluationCounts::default(),
                stage_stats: StageStats::default(),
                elapsed_seconds: elapsed,
                unclassified_columns: unclassified,
                burst_batch_sources: hashbrown::HashMap::new(),
            });
        }

        // -------------------------------------------------------------
        // Step B: Ingest & Normalize (per-row Value or row reason)
        // -------------------------------------------------------------
        let num_qis = self.policy.quasi_identifiers.len();
        let mut normalized_qi_values: Vec<Vec<Result<Value, CoreError>>> =
            Vec::with_capacity(num_qis);

        for qi in &self.policy.quasi_identifiers {
            let col_idx = schema.index_of(&qi.column).unwrap();
            let col_arr = batch.column(col_idx);
            let raw_vals = ingest_array_column(col_arr, qi.qi_type, &qi.column)?;

            let mut norm_vals = Vec::with_capacity(num_rows);
            for v_res in raw_vals {
                match v_res {
                    Ok(v) => {
                        let norm = normalize_value(&v, qi.normalize.as_ref());
                        norm_vals.push(norm);
                    }
                    Err(e) => norm_vals.push(Err(e)),
                }
            }
            normalized_qi_values.push(norm_vals);
        }

        // Identify anchor columns
        let anchor_qi_indices: Vec<usize> = self
            .policy
            .quasi_identifiers
            .iter()
            .enumerate()
            .filter(|(_, qi)| self.policy.anchors.contains(&qi.column))
            .map(|(idx, _)| idx)
            .collect();

        // Entity key column if applicable
        let entity_col_idx = if self.policy.subject_model == SubjectModel::Entity {
            self.policy
                .entity_key
                .as_ref()
                .and_then(|ek| schema.index_of(ek).ok())
        } else {
            None
        };

        let mut row_verdicts = vec![RowVerdict::Admitted; num_rows];
        let mut row_reasons = vec![RowReason::None; num_rows];
        let mut candidate_rows = Vec::new();

        for row_idx in 0..num_rows {
            // Check invalid values first (precedence: INVALID_VALUE > MISSING_ANCHOR)
            let mut has_invalid_value = false;
            let mut has_missing_anchor = false;

            for (qi_idx, col_vals) in normalized_qi_values.iter().enumerate() {
                match &col_vals[row_idx] {
                    Ok(val) => {
                        if val.is_null() && anchor_qi_indices.contains(&qi_idx) {
                            has_missing_anchor = true;
                        }
                    }
                    Err(_) => {
                        has_invalid_value = true;
                        break;
                    }
                }
            }

            // Entity key null check
            if !has_invalid_value && !has_missing_anchor {
                if let Some(ek_idx) = entity_col_idx {
                    let col = batch.column(ek_idx);
                    if col.is_null(row_idx) || extract_entity_token(col, row_idx).is_none() {
                        has_missing_anchor = true;
                    }
                }
            }

            if has_invalid_value {
                row_verdicts[row_idx] = RowVerdict::Quarantined;
                row_reasons[row_idx] = RowReason::InvalidValue;
            } else if has_missing_anchor {
                row_verdicts[row_idx] = RowVerdict::Quarantined;
                row_reasons[row_idx] = RowReason::MissingAnchor;
            } else {
                candidate_rows.push(row_idx);
            }
        }

        // -------------------------------------------------------------
        // Step C: Row filters (none in P0)
        // -------------------------------------------------------------

        // -------------------------------------------------------------
        // Step D: Generalize
        // -------------------------------------------------------------
        let mut evaluated_qi_values: Vec<Option<Vec<Value>>> = vec![None; num_rows];
        let mut raw_norm_rows: Vec<Option<Vec<Value>>> = vec![None; num_rows];
        let mut remaining_candidates = Vec::new();

        for &row_idx in &candidate_rows {
            let mut gen_vals = Vec::with_capacity(num_qis);
            let mut norm_vals_row = Vec::with_capacity(num_qis);
            let mut out_of_domain = false;

            for (qi_idx, qi) in self.policy.quasi_identifiers.iter().enumerate() {
                let norm_val = normalized_qi_values[qi_idx][row_idx].as_ref().unwrap();
                norm_vals_row.push(norm_val.clone());
                match generalize_value(norm_val, qi.generalize.as_ref()) {
                    Ok(gv) => gen_vals.push(gv),
                    Err(_) => {
                        out_of_domain = true;
                        break;
                    }
                }
            }

            if out_of_domain {
                row_verdicts[row_idx] = RowVerdict::Quarantined;
                row_reasons[row_idx] = RowReason::OutOfDomain;
            } else {
                evaluated_qi_values[row_idx] = Some(gen_vals);
                raw_norm_rows[row_idx] = Some(norm_vals_row);
                remaining_candidates.push(row_idx);
            }
        }

        // Capture raw normalized QI values even on INVALID_VALUE / MISSING_ANCHOR / OUT_OF_DOMAIN
        // rows where possible, if vault_ctx is active
        if self.vault_ctx.is_some() {
            for (row_idx, slot) in raw_norm_rows.iter_mut().enumerate() {
                if slot.is_none() {
                    let vals: Vec<Value> = (0..num_qis)
                        .map(|qi_idx| {
                            normalized_qi_values[qi_idx][row_idx]
                                .as_ref()
                                .cloned()
                                .unwrap_or(Value::Null)
                        })
                        .collect();
                    *slot = Some(vals);
                }
            }
        }

        // Extract primary sensitive attribute values when l_diversity is configured
        let mut row_sensitive_values: Vec<Option<Value>> = vec![None; num_rows];
        if self.policy.l_diversity.is_some() && !self.policy.sensitive_columns.is_empty() {
            let sens_col_name = &self.policy.sensitive_columns[0];
            if let Ok(col_idx) = schema.index_of(sens_col_name) {
                let col_arr = batch.column(col_idx);
                let inferred_type = match col_arr.data_type() {
                    DataType::Int8
                    | DataType::Int16
                    | DataType::Int32
                    | DataType::Int64
                    | DataType::UInt8
                    | DataType::UInt16
                    | DataType::UInt32
                    | DataType::UInt64 => QiType::Integer,
                    DataType::Float32 | DataType::Float64 => QiType::Float,
                    DataType::Boolean => QiType::Boolean,
                    DataType::Date32 => QiType::Date,
                    DataType::Timestamp(_, _) => QiType::Timestamp,
                    _ => QiType::String,
                };
                if let Ok(ingested) = ingest_array_column(col_arr, inferred_type, sens_col_name) {
                    for (r, v_res) in ingested.into_iter().enumerate() {
                        if let Ok(v) = v_res {
                            row_sensitive_values[r] = Some(v);
                        }
                    }
                }
            }
        }

        // -------------------------------------------------------------
        // Step D.2: Provenance source extraction & Burst detection (P2)
        // -------------------------------------------------------------
        let mut row_provenance_sources: Vec<Option<String>> = vec![None; num_rows];
        if let Some(prov_cfg) = &self.policy.provenance {
            if let Ok(col_idx) = schema.index_of(&prov_cfg.column) {
                let col = batch.column(col_idx);
                for &r in &remaining_candidates {
                    if !col.is_null(r) {
                        let src_str = if col.data_type() == &DataType::Utf8 {
                            col.as_string::<i32>().value(r).to_string()
                        } else if col.data_type() == &DataType::Int64 {
                            col.as_primitive::<arrow_array::types::Int64Type>()
                                .value(r)
                                .to_string()
                        } else {
                            format!("{:?}", col)
                        };
                        row_provenance_sources[r] = Some(src_str);
                    }
                }
            }
        }

        let mut burst_batch_sources: hashbrown::HashMap<String, usize> = hashbrown::HashMap::new();
        if let Some(burst_cfg) = &self.policy.burst {
            if let Ok(col_idx) = schema.index_of(&burst_cfg.source_column) {
                let col = batch.column(col_idx);
                let mut source_per_row: Vec<Option<String>> = vec![None; num_rows];
                for &r in &remaining_candidates {
                    if !col.is_null(r) {
                        let src_str = if col.data_type() == &DataType::Utf8 {
                            col.as_string::<i32>().value(r).to_string()
                        } else if col.data_type() == &DataType::Int64 {
                            col.as_primitive::<arrow_array::types::Int64Type>()
                                .value(r)
                                .to_string()
                        } else {
                            format!("{:?}", col)
                        };
                        *burst_batch_sources.entry(src_str.clone()).or_insert(0) += 1;
                        source_per_row[r] = Some(src_str);
                    }
                }

                let now_secs = std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap_or_default()
                    .as_secs_f64();

                let mut burst_quarantined_sources: hashbrown::HashSet<String> =
                    hashbrown::HashSet::new();
                if let Some(history) = self.burst_history {
                    for (src, &batch_count) in &burst_batch_sources {
                        if let Some(entries) = history.get(src) {
                            let window_start = now_secs - burst_cfg.window_seconds;
                            let window_samples: Vec<f64> = entries
                                .iter()
                                .filter(|(t, _)| *t >= window_start)
                                .map(|(_, c)| *c as f64)
                                .collect();

                            if window_samples.len() >= burst_cfg.min_samples {
                                let n = window_samples.len() as f64;
                                let mean = window_samples.iter().sum::<f64>() / n;
                                let variance = window_samples
                                    .iter()
                                    .map(|x| (x - mean).powi(2))
                                    .sum::<f64>()
                                    / (n - 1.0);
                                let stddev = variance.sqrt();
                                let z_score = if stddev > 1e-6 {
                                    (batch_count as f64 - mean) / stddev
                                } else if batch_count as f64 > mean {
                                    f64::INFINITY
                                } else {
                                    0.0
                                };
                                if z_score > burst_cfg.max_z_score {
                                    burst_quarantined_sources.insert(src.clone());
                                }
                            }
                        }
                    }
                }

                if !burst_quarantined_sources.is_empty() {
                    remaining_candidates.retain(|&r| {
                        if let Some(src) = &source_per_row[r] {
                            if burst_quarantined_sources.contains(src) {
                                row_verdicts[r] = RowVerdict::Quarantined;
                                row_reasons[r] = RowReason::Burst;
                                return false;
                            }
                        }
                        true
                    });
                }
            }
        }

        // -------------------------------------------------------------
        // Step E: Aggregate candidate counts per class
        // -------------------------------------------------------------
        let mut provisional_dicts: Vec<BatchProvisionalDict> =
            vec![BatchProvisionalDict::new(); num_qis];
        let mut row_class_keys: Vec<Option<ClassKey>> = vec![None; num_rows];
        let mut row_entity_ids: Vec<Option<u128>> = vec![None; num_rows];

        for &row_idx in &remaining_candidates {
            let vals = evaluated_qi_values[row_idx].as_ref().unwrap();
            let mut ck = ClassKey::with_capacity(num_qis);

            for (dim, val) in vals.iter().enumerate() {
                let code = if let Some(c) = self.dictionaries[dim].get_code(val) {
                    c
                } else {
                    provisional_dicts[dim].get_or_create(val)
                };
                ck.push(code);
            }

            row_class_keys[row_idx] = Some(ck);

            // Extract entity id if ENTITY model
            if let Some(ek_idx) = entity_col_idx {
                let col = batch.column(ek_idx);
                let ent_id = extract_entity_token(col, row_idx).unwrap_or(0);
                row_entity_ids[row_idx] = Some(ent_id);
            }
        }

        // Determine execution path (LLR-GATE-005)
        let is_small_path = match options.path {
            ExecutionPath::Small => true,
            ExecutionPath::Large => false,
            ExecutionPath::Auto => num_rows <= options.small_batch_max_rows,
        };

        let mut stage_stats = StageStats::default();

        // -------------------------------------------------------------
        // Step F: Decide per class (in deterministic sorted ClassKey order)
        // -------------------------------------------------------------
        if is_small_path {
            self.decide_small_path(
                &remaining_candidates,
                &row_class_keys,
                &row_entity_ids,
                &evaluated_qi_values,
                &row_provenance_sources,
                &row_sensitive_values,
                &mut row_verdicts,
                &mut row_reasons,
                &mut stage_stats,
            )?;
        } else {
            self.decide_large_path(
                &remaining_candidates,
                &row_class_keys,
                &row_entity_ids,
                &evaluated_qi_values,
                &row_provenance_sources,
                &row_sensitive_values,
                &mut row_verdicts,
                &mut row_reasons,
                &mut stage_stats,
            )?;
        }

        // -------------------------------------------------------------
        // Step G: Fixpoint check & ALL_OR_NOTHING handling (AEG-QUA-005)
        // -------------------------------------------------------------
        if self
            .policy
            .transaction_mode
            .eq_ignore_ascii_case("ALL_OR_NOTHING")
        {
            let any_non_admitted = row_verdicts.iter().any(|&v| v != RowVerdict::Admitted);

            if any_non_admitted {
                if self
                    .policy
                    .all_or_nothing_action
                    .eq_ignore_ascii_case("REJECT")
                {
                    let mut reasons = Vec::new();
                    for &r in &row_reasons {
                        if r != RowReason::None {
                            reasons.push(r.as_str().to_string());
                        }
                    }
                    return Err(CoreError::BatchRejected { reasons });
                } else {
                    // All otherwise admissible rows go to quarantine with ALL_OR_NOTHING
                    for (i, v) in row_verdicts.iter_mut().enumerate() {
                        if *v == RowVerdict::Admitted {
                            *v = RowVerdict::Quarantined;
                            row_reasons[i] = RowReason::AllOrNothing;
                        }
                    }
                }
            }
        }

        // -------------------------------------------------------------
        // Construct Deltas & Quarantine Deltas
        // -------------------------------------------------------------
        let is_shadow = self.policy.mode == OperatingMode::Shadow;

        let (deltas, quarantine_deltas) = self.build_deltas(
            num_rows,
            &row_verdicts,
            &row_reasons,
            &row_class_keys,
            &row_entity_ids,
            &row_provenance_sources,
            &row_sensitive_values,
            &evaluated_qi_values,
            &provisional_dicts,
            batch_id,
            is_shadow,
        );

        // -------------------------------------------------------------
        // Compute Counts & Batch Verdict
        // -------------------------------------------------------------
        let mut counts = EvaluationCounts {
            total: num_rows,
            ..Default::default()
        };

        for (i, &v) in row_verdicts.iter().enumerate() {
            match v {
                RowVerdict::Admitted => counts.admitted += 1,
                RowVerdict::Quarantined => counts.quarantined += 1,
                RowVerdict::Spooled => counts.spooled += 1,
            }
            match row_reasons[i] {
                RowReason::None => {}
                RowReason::BelowK => counts.below_k += 1,
                RowReason::MissingAnchor => counts.missing_anchor += 1,
                RowReason::InvalidValue => counts.invalid_value += 1,
                RowReason::OutOfDomain => counts.out_of_domain += 1,
                RowReason::Provenance => counts.provenance += 1,
                RowReason::Burst => counts.burst += 1,
                RowReason::AllOrNothing => counts.all_or_nothing += 1,
                RowReason::MemoryPressure => counts.memory_pressure += 1,
                RowReason::DegradedMode => counts.degraded_mode += 1,
                RowReason::IndexInconsistency => counts.index_inconsistency += 1,
                RowReason::EngineFault => counts.engine_fault += 1,
                RowReason::BelowL => counts.below_l += 1,
            }
        }

        let overall_verdict = if counts.admitted == num_rows {
            "APPROVED".to_string()
        } else if counts.quarantined == num_rows {
            "QUARANTINED".to_string()
        } else if counts.spooled == num_rows {
            "SPOOLED".to_string()
        } else {
            "PARTIAL".to_string()
        };

        // -------------------------------------------------------------
        // Build Output Batches (output.rs)
        // -------------------------------------------------------------
        let output_batches = build_output_batches_with_vault(
            batch,
            batch_id,
            self.policy,
            self.policy_hash,
            self.audit_key,
            &row_verdicts,
            &row_reasons,
            &evaluated_qi_values,
            Some(&raw_norm_rows),
            &row_class_keys,
            options,
            self.vault_ctx.as_ref(),
        )?;

        let elapsed = start_time.elapsed().as_secs_f64();

        Ok(EvaluationPlan {
            batch_id: batch_id.to_string(),
            policy_hash: self.policy_hash.to_string(),
            base_seq: self.base_seq,
            base_watermark: self.base_watermark.to_string(),
            verdict: overall_verdict,
            row_verdict: row_verdicts.into_iter().map(|v| v as u8).collect(),
            row_reason: row_reasons.into_iter().map(|r| r as u8).collect(),
            admitted: output_batches.admitted,
            quarantined: output_batches.quarantined,
            spooled: output_batches.spooled,
            deltas,
            quarantine_deltas,
            counts,
            stage_stats,
            elapsed_seconds: elapsed,
            unclassified_columns: unclassified,
            burst_batch_sources,
        })
    }

    /// Step F decision procedure for Small Path (sort candidate rows by class key and scan runs).
    #[allow(clippy::too_many_arguments)]
    fn decide_small_path(
        &self,
        candidate_rows: &[usize],
        row_class_keys: &[Option<ClassKey>],
        row_entity_ids: &[Option<u128>],
        evaluated_qi_values: &[Option<Vec<Value>>],
        row_provenance_sources: &[Option<String>],
        row_sensitive_values: &[Option<Value>],
        row_verdicts: &mut [RowVerdict],
        row_reasons: &mut [RowReason],
        stats: &mut StageStats,
    ) -> Result<(), CoreError> {
        if candidate_rows.is_empty() {
            return Ok(());
        }

        // Collect (ClassKey, row_index, Option<entity_id>)
        let mut items: Vec<(&ClassKey, usize, Option<u128>)> = candidate_rows
            .iter()
            .map(|&idx| {
                (
                    row_class_keys[idx].as_ref().unwrap(),
                    idx,
                    row_entity_ids[idx],
                )
            })
            .collect();

        // Sort by ClassKey, then row index for stability
        items.sort_by(|a, b| a.0.cmp(b.0).then_with(|| a.1.cmp(&b.1)));

        let mut start = 0;
        while start < items.len() {
            let mut end = start + 1;
            while end < items.len() && items[end].0 == items[start].0 {
                end += 1;
            }

            let class_key = items[start].0;
            let class_rows: Vec<usize> = items[start..end].iter().map(|it| it.1).collect();
            let entities: Vec<u128> = items[start..end].iter().filter_map(|it| it.2).collect();
            let sources: Vec<String> = class_rows
                .iter()
                .filter_map(|&r| row_provenance_sources[r].clone())
                .collect();

            let (verdict, reason) = self.decide_single_class(
                class_key,
                &class_rows,
                &entities,
                &sources,
                evaluated_qi_values,
                row_sensitive_values,
                stats,
            )?;

            for &idx in &class_rows {
                row_verdicts[idx] = verdict;
                row_reasons[idx] = reason;
            }

            start = end;
        }

        Ok(())
    }

    /// Step F decision procedure for Large Path (hash aggregation, sorted class keys).
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    fn decide_large_path(
        &self,
        candidate_rows: &[usize],
        row_class_keys: &[Option<ClassKey>],
        row_entity_ids: &[Option<u128>],
        evaluated_qi_values: &[Option<Vec<Value>>],
        row_provenance_sources: &[Option<String>],
        row_sensitive_values: &[Option<Value>],
        row_verdicts: &mut [RowVerdict],
        row_reasons: &mut [RowReason],
        stats: &mut StageStats,
    ) -> Result<(), CoreError> {
        if candidate_rows.is_empty() {
            return Ok(());
        }

        let mut map: HashMap<ClassKey, (Vec<usize>, Vec<u128>, Vec<String>)> = HashMap::new();
        for &idx in candidate_rows {
            let ck = row_class_keys[idx].as_ref().unwrap();
            let entry = map
                .entry(ck.clone())
                .or_insert_with(|| (Vec::new(), Vec::new(), Vec::new()));
            entry.0.push(idx);
            if let Some(ent) = row_entity_ids[idx] {
                entry.1.push(ent);
            }
            if let Some(src) = &row_provenance_sources[idx] {
                entry.2.push(src.clone());
            }
        }

        let mut sorted_keys: Vec<ClassKey> = map.keys().cloned().collect();
        sorted_keys.sort();

        for ck in &sorted_keys {
            let (class_rows, entities, sources) = map.get(ck).unwrap();
            let (verdict, reason) = self.decide_single_class(
                ck,
                class_rows,
                entities,
                sources,
                evaluated_qi_values,
                row_sensitive_values,
                stats,
            )?;

            for &idx in class_rows {
                row_verdicts[idx] = verdict;
                row_reasons[idx] = reason;
            }
        }

        Ok(())
    }

    fn satisfies_l_diversity(
        &self,
        class_key: &ClassKey,
        class_rows: &[usize],
        row_sensitive_values: &[Option<Value>],
    ) -> bool {
        let Some(ld) = &self.policy.l_diversity else {
            return true;
        };
        if !ld.mode.eq_ignore_ascii_case("ENFORCE") || self.policy.sensitive_columns.is_empty() {
            return true;
        }
        let mut temp_prov = BatchProvisionalDict::new();
        let mut cand_counts: SmallVec<[(u32, u32); 8]> = SmallVec::new();
        for &r in class_rows {
            if let Some(val) = &row_sensitive_values[r] {
                let code = if let Some(sd) = self.sensitive_dict {
                    sd.get_code(val)
                        .unwrap_or_else(|| temp_prov.get_or_create(val))
                } else {
                    temp_prov.get_or_create(val)
                };
                if let Some(entry) = cand_counts.iter_mut().find(|(c, _)| *c == code) {
                    entry.1 += 1;
                } else {
                    cand_counts.push((code, 1));
                }
            }
        }
        let eff_l = self
            .trie
            .effective_l_with_candidates(class_key, &cand_counts);
        eff_l + 1e-9 >= ld.min_l
    }

    /// Normative Step F decision logic for a single class.
    #[allow(clippy::too_many_arguments)]
    fn decide_single_class(
        &self,
        class_key: &ClassKey,
        class_rows: &[usize],
        entities: &[u128],
        sources: &[String],
        evaluated_qi_values: &[Option<Vec<Value>>],
        row_sensitive_values: &[Option<Value>],
        stats: &mut StageStats,
    ) -> Result<(RowVerdict, RowReason), CoreError> {
        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let mut unique_entities: SmallVec<[u128; 8]> = SmallVec::from_slice(entities);
        unique_entities.sort_unstable();
        unique_entities.dedup();

        let cand_count = if is_entity {
            unique_entities.len() as u32
        } else {
            class_rows.len() as u32
        };

        let k = self.policy.k;

        // Check provenance diversity (AEG-ADV-003)
        let satisfies_provenance = if let Some(prov_cfg) = &self.policy.provenance {
            let mut distinct_sources: hashbrown::HashSet<&str> = hashbrown::HashSet::new();
            if let Some(history) = self.provenance_sources {
                if let Some(hist_set) = history.get(class_key) {
                    for s in hist_set {
                        distinct_sources.insert(s.as_str());
                    }
                }
            }
            for s in sources {
                distinct_sources.insert(s.as_str());
            }
            distinct_sources.len() >= prov_cfg.min_distinct_sources
        } else {
            true
        };

        // F.1: Short-circuit (candidate_count(t) >= k)
        if cand_count >= k {
            stats.short_circuit += 1;
            if !satisfies_provenance {
                return Ok((RowVerdict::Quarantined, RowReason::Provenance));
            }
            if !self.satisfies_l_diversity(class_key, class_rows, row_sensitive_values) {
                return Ok((RowVerdict::Quarantined, RowReason::BelowL));
            }
            return Ok((RowVerdict::Admitted, RowReason::None));
        }

        // F.2: Stage 1 void evaluation (if available and fresh)
        if let Some(s1) = self.stage1 {
            if s1.is_fresh(self.base_seq) {
                stats.stage1_evaluated += 1;

                // Build value map for Stage 1 evaluation from the first row of this class
                let first_idx = class_rows[0];
                let row_vals = evaluated_qi_values[first_idx].as_ref().unwrap();
                let mut col_val_map = HashMap::new();
                for (dim, val) in row_vals.iter().enumerate() {
                    let col_name = self.policy.quasi_identifiers[dim].column.clone();
                    col_val_map.insert(col_name, val.clone());
                }

                // Check void on Stage 1
                if s1.check_void(&col_val_map) {
                    stats.stage1_void += 1;

                    // Consistency cross-check per AEG-SPA-007 (c)
                    let run_cross_check =
                        match self.policy.stage1.cross_check.mode.to_lowercase().as_str() {
                            "always" => true,
                            "sampled" => {
                                let rate = self.policy.stage1.cross_check.rate.unwrap_or(0.01);
                                rand::thread_rng().gen::<f64>() <= rate
                            }
                            _ => false,
                        };

                    if run_cross_check {
                        stats.cross_checks += 1;
                        let s2_count = self.trie.lookup(class_key);
                        if s2_count > 0 {
                            stats.cross_check_failures += 1;
                            return Err(CoreError::IndexInconsistency { class_count: 1 });
                        }
                    }

                    return Ok((RowVerdict::Quarantined, RowReason::BelowK));
                }
            }
        }

        // F.3: Stage 2 lookup (if not degraded)
        if !self.degraded {
            stats.stage2_lookups += 1;

            // Memory check: new class beyond ceiling -> SPOOLED / MEMORY_PRESSURE
            if self.trie.is_saturated() && self.trie.lookup_leaf_id(class_key).is_none() {
                return Ok((RowVerdict::Spooled, RowReason::MemoryPressure));
            }

            if is_entity {
                let (admitted, _hist, _new_ents) =
                    self.trie
                        .evaluate_class_entity_admission(class_key, &unique_entities, k);
                if admitted {
                    if !satisfies_provenance {
                        Ok((RowVerdict::Quarantined, RowReason::Provenance))
                    } else if !self.satisfies_l_diversity(
                        class_key,
                        class_rows,
                        row_sensitive_values,
                    ) {
                        Ok((RowVerdict::Quarantined, RowReason::BelowL))
                    } else {
                        Ok((RowVerdict::Admitted, RowReason::None))
                    }
                } else {
                    Ok((RowVerdict::Quarantined, RowReason::BelowK))
                }
            } else {
                let hist = self.trie.lookup(class_key);
                if hist + cand_count >= k {
                    if !satisfies_provenance {
                        Ok((RowVerdict::Quarantined, RowReason::Provenance))
                    } else if !self.satisfies_l_diversity(
                        class_key,
                        class_rows,
                        row_sensitive_values,
                    ) {
                        Ok((RowVerdict::Quarantined, RowReason::BelowL))
                    } else {
                        Ok((RowVerdict::Admitted, RowReason::None))
                    }
                } else {
                    Ok((RowVerdict::Quarantined, RowReason::BelowK))
                }
            }
        } else {
            // Degraded mode: Stage 2 unavailable; classes not resolved by steps 1-2 are spooled
            Ok((RowVerdict::Spooled, RowReason::DegradedMode))
        }
    }

    /// Builds commit deltas and quarantine deltas.
    #[allow(clippy::too_many_arguments, clippy::type_complexity)]
    fn build_deltas(
        &self,
        num_rows: usize,
        row_verdicts: &[RowVerdict],
        row_reasons: &[RowReason],
        row_class_keys: &[Option<ClassKey>],
        row_entity_ids: &[Option<u128>],
        row_provenance_sources: &[Option<String>],
        row_sensitive_values: &[Option<Value>],
        evaluated_qi_values: &[Option<Vec<Value>>],
        provisional_dicts: &[BatchProvisionalDict],
        batch_id: &str,
        is_shadow: bool,
    ) -> (Vec<ClassDelta>, Vec<QuarantineDelta>) {
        let mut class_to_admitted_rows: HashMap<
            ClassKey,
            (
                u32,
                HashMap<u128, u32>,
                hashbrown::HashSet<String>,
                usize,
                HashMap<Value, u32>,
            ),
        > = HashMap::new();
        let mut class_to_quarantined_rows: HashMap<
            ClassKey,
            (u32, SmallVec<[u128; 4]>, Vec<String>, usize),
        > = HashMap::new();

        for i in 0..num_rows {
            let v = row_verdicts[i];
            let r = row_reasons[i];

            if let Some(ck) = &row_class_keys[i] {
                if is_shadow || v == RowVerdict::Admitted {
                    let entry = class_to_admitted_rows.entry(ck.clone()).or_insert_with(|| {
                        (
                            0,
                            HashMap::new(),
                            hashbrown::HashSet::new(),
                            i,
                            HashMap::new(),
                        )
                    });
                    entry.0 += 1;
                    if let Some(ent) = row_entity_ids[i] {
                        *entry.1.entry(ent).or_insert(0) += 1;
                    }
                    if let Some(src) = &row_provenance_sources[i] {
                        entry.2.insert(src.clone());
                    }
                    if let Some(sval) = &row_sensitive_values[i] {
                        *entry.4.entry(sval.clone()).or_insert(0) += 1;
                    }
                } else if v == RowVerdict::Quarantined
                    && (r == RowReason::BelowK || r == RowReason::Provenance)
                {
                    let entry = class_to_quarantined_rows
                        .entry(ck.clone())
                        .or_insert_with(|| (0, SmallVec::new(), Vec::new(), i));
                    entry.0 += 1;
                    if let Some(ent) = row_entity_ids[i] {
                        if !entry.1.contains(&ent) {
                            entry.1.push(ent);
                        }
                    }
                    entry.2.push(format!("{batch_id}:{i}"));
                }
            }
        }

        // Build ClassDeltas
        let mut deltas = Vec::with_capacity(class_to_admitted_rows.len());
        for (ck, (row_count, ent_counts, sources_set, sample_row_idx, sens_map)) in
            class_to_admitted_rows
        {
            // Find novel values for this class key
            let mut novel_values = Vec::new();
            if let Some(row_vals) = &evaluated_qi_values[sample_row_idx] {
                for (dim, &code) in ck.iter().enumerate() {
                    if is_provisional(code) {
                        if let Some(val) = provisional_dicts[dim].get_value(code) {
                            novel_values.push(NovelValue {
                                dimension: dim,
                                provisional_code: code,
                                value: val.clone(),
                            });
                        } else {
                            novel_values.push(NovelValue {
                                dimension: dim,
                                provisional_code: code,
                                value: row_vals[dim].clone(),
                            });
                        }
                    }
                }
            }

            let mut ent_vec: SmallVec<[(u128, u32); 4]> = SmallVec::new();
            for (ent, cnt) in ent_counts {
                ent_vec.push((ent, cnt));
            }
            ent_vec.sort_by_key(|e| e.0);

            let mut sources_vec: Vec<String> = sources_set.into_iter().collect();
            sources_vec.sort();

            let mut sens_vec: Vec<(Value, u32)> = sens_map.into_iter().collect();
            sens_vec.sort_by(|a, b| a.0.cmp(&b.0));

            deltas.push(ClassDelta {
                class_key: ck,
                novel_values,
                row_count,
                entity_counts: ent_vec,
                sources: sources_vec,
                sensitive_counts: sens_vec,
            });
        }
        deltas.sort_by(|a, b| a.class_key.cmp(&b.class_key));

        // Build QuarantineDeltas
        let mut q_deltas = Vec::with_capacity(class_to_quarantined_rows.len());
        for (ck, (rows, mut entities, row_ids, sample_row_idx)) in class_to_quarantined_rows {
            entities.sort_unstable();
            let mut novel_values = Vec::new();
            if let Some(row_vals) = &evaluated_qi_values[sample_row_idx] {
                for (dim, &code) in ck.iter().enumerate() {
                    if is_provisional(code) {
                        if let Some(val) = provisional_dicts[dim].get_value(code) {
                            novel_values.push(NovelValue {
                                dimension: dim,
                                provisional_code: code,
                                value: val.clone(),
                            });
                        } else {
                            novel_values.push(NovelValue {
                                dimension: dim,
                                provisional_code: code,
                                value: row_vals[dim].clone(),
                            });
                        }
                    }
                }
            }
            q_deltas.push(QuarantineDelta {
                class_key: ck,
                novel_values,
                rows,
                entities,
                row_ids,
            });
        }
        q_deltas.sort_by(|a, b| a.class_key.cmp(&b.class_key));

        (deltas, q_deltas)
    }
}

/// Standalone evaluation entry point.
#[allow(clippy::too_many_arguments)]
pub fn evaluate_batch(
    batch: &RecordBatch,
    batch_id: &str,
    policy: &Policy,
    policy_hash: &str,
    dictionaries: &[Dictionary],
    trie: &Trie,
    stage1: Option<&Stage1Index>,
    base_seq: u64,
    base_watermark: &str,
    degraded: bool,
    audit_key: Option<&[u8]>,
    options: &EvalOptions,
) -> Result<EvaluationPlan, CoreError> {
    let evaluator = GateEvaluator::new(
        policy,
        policy_hash,
        dictionaries,
        trie,
        stage1,
        base_seq,
        base_watermark,
        degraded,
        audit_key,
    );
    evaluator.evaluate(batch, batch_id, options)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::policy::parse_and_validate_policy;
    use crate::stage1::{Stage1Index, UnitBounds};
    use arrow_array::{ArrayRef, Int64Array, RecordBatch, StringArray};
    use arrow_schema::{DataType, Field, Schema};
    use std::sync::Arc;

    fn sample_policy_json(k: u32, mode: &str, tx_mode: &str, ao_action: &str) -> String {
        format!(
            r#"{{
                "policy_version": "1.0.0",
                "status": "approved",
                "table": {{ "adapter": "duckdb", "name": "patients" }},
                "integration_mode": "SDK",
                "mode": "{mode}",
                "k": {k},
                "subject_model": "EVENT",
                "event_attestation": {{
                    "attested_by": "Dr. Smith",
                    "attested_at": "2026-10-15T00:00:00Z",
                    "reason": "clinical trial"
                }},
                "quasi_identifiers": [
                    {{ "column": "age", "type": "integer" }},
                    {{ "column": "zip", "type": "string" }}
                ],
                "anchors": ["age"],
                "identifiers": [
                    {{ "column": "mrn", "form": "REMOVED" }}
                ],
                "enforcement": {{
                    "approved_by": "steward",
                    "approved_at": "2026-10-15T00:00:00Z"
                }},
                "operational_columns": ["ingested_at"],
                "sensitive_columns": ["diagnosis"],
                "transaction_mode": "{tx_mode}",
                "all_or_nothing_action": "{ao_action}"
            }}"#
        )
    }

    fn sample_entity_policy_json(k: u32) -> String {
        format!(
            r#"{{
                "policy_version": "1.0.0",
                "status": "approved",
                "table": {{ "adapter": "duckdb", "name": "encounters" }},
                "integration_mode": "SDK",
                "mode": "ENFORCE",
                "k": {k},
                "subject_model": "ENTITY",
                "entity_key": "patient_token",
                "enforcement": {{
                    "approved_by": "steward",
                    "approved_at": "2026-10-15T00:00:00Z"
                }},
                "quasi_identifiers": [
                    {{ "column": "age", "type": "integer" }},
                    {{ "column": "zip", "type": "string" }}
                ],
                "anchors": ["age"],
                "identifiers": [
                    {{ "column": "patient_token", "form": "KEYED_TOKEN", "subject": true }}
                ],
                "operational_columns": ["ingested_at"],
                "sensitive_columns": ["diagnosis"]
            }}"#
        )
    }

    fn create_test_batch(
        ages: &[Option<i64>],
        zips: &[Option<&str>],
        diagnoses: &[&str],
    ) -> RecordBatch {
        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int64, true),
            Field::new("zip", DataType::Utf8, true),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("ingested_at", DataType::Utf8, false),
        ]));

        let age_arr = Arc::new(Int64Array::from(ages.to_vec())) as ArrayRef;
        let zip_arr = Arc::new(StringArray::from(zips.to_vec())) as ArrayRef;
        let diag_arr =
            Arc::new(StringArray::from_iter_values(diagnoses.iter().copied())) as ArrayRef;
        let ing_arr = Arc::new(StringArray::from_iter_values(std::iter::repeat_n(
            "2026-10-16T12:00:00Z",
            ages.len(),
        ))) as ArrayRef;

        RecordBatch::try_new(schema, vec![age_arr, zip_arr, diag_arr, ing_arr]).unwrap()
    }

    #[test]
    fn test_batch_id_validation() {
        assert!(validate_batch_id("batch-001").is_ok());
        assert!(validate_batch_id("b_1.2:3#4").is_ok());
        assert!(validate_batch_id("").is_err());
        assert!(validate_batch_id(&"a".repeat(201)).is_err());
        assert!(validate_batch_id("batch with spaces").is_err());
        assert!(validate_batch_id("batch$bad").is_err());
    }

    #[test]
    fn test_missing_qi_column_aeg_sch_001() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int64, true),
            // "zip" is missing!
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("ingested_at", DataType::Utf8, false),
        ]));
        let batch = RecordBatch::try_new(
            schema,
            vec![
                Arc::new(Int64Array::from(vec![30])),
                Arc::new(StringArray::from(vec!["A"])),
                Arc::new(StringArray::from(vec!["B"])),
            ],
        )
        .unwrap();

        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);
        let opts = EvalOptions::default();

        let res = evaluate_batch(
            &batch, "b1", &policy, "hash", &dicts, &trie, None, 1, "w1", false, None, &opts,
        );
        match res {
            Err(CoreError::SchemaMismatch { column, .. }) => assert_eq!(column, "zip"),
            other => panic!("Expected SchemaMismatch for zip, got {other:?}"),
        }
    }

    #[test]
    fn test_unclassified_columns_aeg_sch_002_aeg_pol_009() {
        let policy_enforce = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);
        let opts = EvalOptions::default();

        // 1. Demographic unclassified column -> demographic_hint = true
        let schema_demo = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int64, true),
            Field::new("zip", DataType::Utf8, true),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("ingested_at", DataType::Utf8, false),
            Field::new("patient_ethnicity", DataType::Utf8, false), // Unclassified demographic
        ]));
        let batch_demo = RecordBatch::try_new(
            schema_demo,
            vec![
                Arc::new(Int64Array::from(vec![30])),
                Arc::new(StringArray::from(vec!["02138"])),
                Arc::new(StringArray::from(vec!["flu"])),
                Arc::new(StringArray::from(vec!["now"])),
                Arc::new(StringArray::from(vec!["asian"])),
            ],
        )
        .unwrap();

        match evaluate_batch(
            &batch_demo,
            "b1",
            &policy_enforce,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &opts,
        ) {
            Err(CoreError::UnclassifiedColumn {
                columns,
                demographic_hint,
            }) => {
                assert_eq!(columns, vec!["patient_ethnicity"]);
                assert!(demographic_hint);
            }
            other => {
                panic!("Expected UnclassifiedColumn with demographic_hint=true, got {other:?}")
            }
        }

        // 2. Non-demographic unclassified column -> demographic_hint = false
        let schema_non_demo = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int64, true),
            Field::new("zip", DataType::Utf8, true),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("ingested_at", DataType::Utf8, false),
            Field::new("temp_buffer_code", DataType::Utf8, false),
        ]));
        let batch_non_demo = RecordBatch::try_new(
            schema_non_demo,
            vec![
                Arc::new(Int64Array::from(vec![30])),
                Arc::new(StringArray::from(vec!["02138"])),
                Arc::new(StringArray::from(vec!["flu"])),
                Arc::new(StringArray::from(vec!["now"])),
                Arc::new(StringArray::from(vec!["xyz"])),
            ],
        )
        .unwrap();

        match evaluate_batch(
            &batch_non_demo,
            "b1",
            &policy_enforce,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &opts,
        ) {
            Err(CoreError::UnclassifiedColumn {
                columns,
                demographic_hint,
            }) => {
                assert_eq!(columns, vec!["temp_buffer_code"]);
                assert!(!demographic_hint);
            }
            other => {
                panic!("Expected UnclassifiedColumn with demographic_hint=false, got {other:?}")
            }
        }

        // 3. SHADOW mode: unclassified columns do NOT error, but are recorded in plan
        let policy_shadow = parse_and_validate_policy(&sample_policy_json(
            5,
            "SHADOW",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let plan = evaluate_batch(
            &batch_demo,
            "b1",
            &policy_shadow,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &opts,
        )
        .unwrap();
        assert_eq!(plan.unclassified_columns, vec!["patient_ethnicity"]);
        assert!(plan.admitted.is_some());
    }

    #[test]
    fn test_row_reason_precedence_llr_gate_001() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);
        let opts = EvalOptions::default();

        // Row 0: Valid row
        // Row 1: Null anchor (age is null) -> MISSING_ANCHOR
        // Row 2: Valid
        let batch = create_test_batch(
            &[Some(30), None, Some(40)],
            &[Some("02138"), Some("02138"), Some("02138")],
            &["diag1", "diag2", "diag3"],
        );

        let plan = evaluate_batch(
            &batch, "b1", &policy, "hash", &dicts, &trie, None, 1, "w1", false, None, &opts,
        )
        .unwrap();
        assert_eq!(plan.row_verdict[1], RowVerdict::Quarantined as u8);
        assert_eq!(plan.row_reason[1], RowReason::MissingAnchor as u8);
    }

    #[test]
    fn test_short_circuit_and_history_lookup() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            3,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let mut d_age = Dictionary::new();
        let mut d_zip = Dictionary::new();
        let code_age = d_age.get_or_insert(&Value::int(30));
        let code_zip = d_zip.get_or_insert(&Value::str("02138"));
        let dicts = vec![d_age, d_zip];

        let mut trie = Trie::new(vec![0, 1], 1024 * 1024);

        // Case 1: 3 rows in batch -> short circuit (3 >= 3)
        let batch3 = create_test_batch(
            &[Some(30), Some(30), Some(30)],
            &[Some("02138"), Some("02138"), Some("02138")],
            &["d1", "d2", "d3"],
        );
        let plan1 = evaluate_batch(
            &batch3,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan1.verdict, "APPROVED");
        assert_eq!(plan1.counts.admitted, 3);
        assert_eq!(plan1.stage_stats.short_circuit, 1);

        // Case 2: 2 rows in batch, history = 0 -> quarantined with BELOW_K
        let batch2 = create_test_batch(
            &[Some(30), Some(30)],
            &[Some("02138"), Some("02138")],
            &["d1", "d2"],
        );
        let plan2 = evaluate_batch(
            &batch2,
            "b2",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan2.verdict, "QUARANTINED");
        assert_eq!(plan2.counts.quarantined, 2);
        assert_eq!(plan2.counts.below_k, 2);
        assert_eq!(plan2.stage_stats.stage2_lookups, 1);

        // Case 3: History has 1 row in trie -> 1 + 2 = 3 >= 3 -> admitted via Stage 2!
        let ck: ClassKey = smallvec::smallvec![code_age, code_zip];
        trie.insert_or_add(&ck, 1).unwrap();

        let plan3 = evaluate_batch(
            &batch2,
            "b3",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan3.verdict, "APPROVED");
        assert_eq!(plan3.counts.admitted, 2);
        assert_eq!(plan3.stage_stats.stage2_lookups, 1);
    }

    #[test]
    fn test_stage1_fast_path_and_no_admit_aeg_spa_007_008() {
        let policy_str = r#"{
            "policy_version": "1.0.0",
            "status": "approved",
            "table": { "adapter": "duckdb", "name": "patients" },
            "integration_mode": "SDK",
            "mode": "ENFORCE",
            "k": 5,
            "subject_model": "EVENT",
            "event_attestation": {
                "attested_by": "Dr. Smith",
                "attested_at": "2026-10-15T00:00:00Z",
                "reason": "clinical"
            },
            "quasi_identifiers": [
                { "column": "age", "type": "integer" }
            ],
            "anchors": ["age"],
            "identifiers": [],
            "enforcement": {
                "approved_by": "steward",
                "approved_at": "2026-10-15T00:00:00Z"
            },
            "operational_columns": [],
            "sensitive_columns": [],
            "stage1": {
                "enabled": true,
                "cliques": [["age"]],
                "cross_check": { "mode": "off" }
            }
        }"#;
        let policy = parse_and_validate_policy(policy_str).unwrap();
        let dicts = vec![Dictionary::new()];
        let trie = Trie::new(vec![0], 1024 * 1024);

        // Stage 1 index covering only age in [0..50]
        let mut bounds = HashMap::new();
        bounds.insert(
            "age".to_string(),
            (Some(Value::int(0)), Some(Value::int(50))),
        );
        let ub = UnitBounds {
            unit_id: "u1".to_string(),
            row_count: Some(100),
            bounds,
        };
        let s1 = Stage1Index::from_unit_bounds(
            &policy,
            vec![ub],
            crate::trie::Watermark::new(1, "w1"),
            true,
        )
        .unwrap();

        // Case 1: age = 88 outside [0..50], count = 1 < 5 -> Stage 1 proves void -> Quarantined with BELOW_K!
        let schema = Arc::new(Schema::new(vec![Field::new("age", DataType::Int64, false)]));
        let batch_void = RecordBatch::try_new(
            schema.clone(),
            vec![Arc::new(Int64Array::from(vec![88])) as ArrayRef],
        )
        .unwrap();

        let plan_void = evaluate_batch(
            &batch_void,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            Some(&s1),
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan_void.row_verdict[0], RowVerdict::Quarantined as u8);
        assert_eq!(plan_void.row_reason[0], RowReason::BelowK as u8);
        assert_eq!(plan_void.stage_stats.stage1_void, 1);
        assert_eq!(plan_void.stage_stats.stage2_lookups, 0); // Fast path skipped Stage 2!

        // Case 2: age = 88 outside [0..50], BUT count = 5 >= 5!
        // AEG-SPA-008: Stage 1 MUST NOT admit. Candidate count >= k admits by short-circuit!
        let batch_sc = RecordBatch::try_new(
            schema,
            vec![Arc::new(Int64Array::from(vec![88, 88, 88, 88, 88])) as ArrayRef],
        )
        .unwrap();

        let plan_sc = evaluate_batch(
            &batch_sc,
            "b2",
            &policy,
            "hash",
            &dicts,
            &trie,
            Some(&s1),
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan_sc.verdict, "APPROVED");
        assert_eq!(plan_sc.counts.admitted, 5);
        assert_eq!(plan_sc.stage_stats.short_circuit, 1);
    }

    #[test]
    fn test_cross_check_consistency_inconsistency_error_aeg_spa_007() {
        let policy_str = r#"{
            "policy_version": "1.0.0",
            "status": "approved",
            "table": { "adapter": "duckdb", "name": "patients" },
            "integration_mode": "SDK",
            "mode": "ENFORCE",
            "k": 5,
            "subject_model": "EVENT",
            "event_attestation": {
                "attested_by": "Dr. Smith",
                "attested_at": "2026-10-15T00:00:00Z",
                "reason": "clinical"
            },
            "quasi_identifiers": [
                { "column": "age", "type": "integer" }
            ],
            "anchors": ["age"],
            "identifiers": [],
            "enforcement": {
                "approved_by": "steward",
                "approved_at": "2026-10-15T00:00:00Z"
            },
            "operational_columns": [],
            "sensitive_columns": [],
            "stage1": {
                "enabled": true,
                "cliques": [["age"]],
                "cross_check": { "mode": "always" }
            }
        }"#;
        let policy = parse_and_validate_policy(policy_str).unwrap();
        let mut d_age = Dictionary::new();
        let code_age = d_age.get_or_insert(&Value::int(88));
        let dicts = vec![d_age];

        let mut trie = Trie::new(vec![0], 1024 * 1024);
        let ck: ClassKey = smallvec::smallvec![code_age];
        // Corrupt trie with count 10 for age=88
        trie.insert_or_add(&ck, 10).unwrap();

        // Stage 1 covers [0..50], so 88 is void
        let mut bounds = HashMap::new();
        bounds.insert(
            "age".to_string(),
            (Some(Value::int(0)), Some(Value::int(50))),
        );
        let ub = UnitBounds {
            unit_id: "u1".to_string(),
            row_count: Some(100),
            bounds,
        };
        let s1 = Stage1Index::from_unit_bounds(
            &policy,
            vec![ub],
            crate::trie::Watermark::new(1, "w1"),
            true,
        )
        .unwrap();

        let schema = Arc::new(Schema::new(vec![Field::new("age", DataType::Int64, false)]));
        let batch = RecordBatch::try_new(
            schema,
            vec![Arc::new(Int64Array::from(vec![88])) as ArrayRef],
        )
        .unwrap();

        // Cross check will detect that Stage 1 void meets non-zero Stage 2 count!
        let res = evaluate_batch(
            &batch,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            Some(&s1),
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        );
        match res {
            Err(CoreError::IndexInconsistency { class_count }) => assert_eq!(class_count, 1),
            other => panic!("Expected IndexInconsistency error, got {other:?}"),
        }
    }

    #[test]
    fn test_degraded_mode_aeg_spa_007() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);

        // In degraded mode with no Stage 1:
        // 1. Class with 5 rows -> admitted (short-circuit works in degraded mode!)
        // 2. Class with 2 rows -> spooled with DEGRADED_MODE (Stage 2 is unavailable!)
        let batch = create_test_batch(
            &[
                Some(20),
                Some(20),
                Some(20),
                Some(20),
                Some(20),
                Some(30),
                Some(30),
            ],
            &[
                Some("Z1"),
                Some("Z1"),
                Some("Z1"),
                Some("Z1"),
                Some("Z1"),
                Some("Z2"),
                Some("Z2"),
            ],
            &["d1", "d2", "d3", "d4", "d5", "d6", "d7"],
        );

        let plan = evaluate_batch(
            &batch,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            true,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan.verdict, "PARTIAL");
        assert_eq!(plan.counts.admitted, 5);
        assert_eq!(plan.counts.spooled, 2);
        assert_eq!(plan.counts.degraded_mode, 2);
        assert!(plan.spooled.is_some());
        assert_eq!(plan.spooled.as_ref().unwrap().num_rows(), 2);
    }

    #[test]
    fn test_memory_pressure_spooling() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let mut d_age = Dictionary::new();
        let mut d_zip = Dictionary::new();
        let code_age = d_age.get_or_insert(&Value::int(20));
        // String dictionary stores normalized (case-folded) values
        let code_zip = d_zip.get_or_insert(&Value::str("z1"));
        let dicts = vec![d_age, d_zip];

        let mut trie = Trie::new(vec![0, 1], 1024 * 1024);
        let existing_ck: ClassKey = smallvec::smallvec![code_age, code_zip];
        trie.insert_or_add(&existing_ck, 10).unwrap();

        // Mark trie as saturated!
        trie.set_saturated(true);

        // Row 0..1: existing class (age 20, zip Z1 -> z1), hist 10 -> admitted!
        // Row 2..3: novel class (age 50, zip Z2 -> z2), not in trie -> SPOOLED / MEMORY_PRESSURE!
        let batch = create_test_batch(
            &[Some(20), Some(20), Some(50), Some(50)],
            &[Some("Z1"), Some("Z1"), Some("Z2"), Some("Z2")],
            &["d1", "d2", "d3", "d4"],
        );

        let plan = evaluate_batch(
            &batch,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan.counts.admitted, 2);
        assert_eq!(plan.counts.spooled, 2);
        assert_eq!(plan.counts.memory_pressure, 2);
        assert_eq!(plan.row_verdict[2], RowVerdict::Spooled as u8);
        assert_eq!(plan.row_reason[2], RowReason::MemoryPressure as u8);
    }

    #[test]
    fn test_all_or_nothing_transaction_mode_aeg_qua_005() {
        // Case 1: REJECT action
        let policy_reject = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ALL_OR_NOTHING",
            "REJECT",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);

        // 1 row below k
        let batch = create_test_batch(&[Some(20)], &[Some("Z1")], &["d1"]);
        let res_reject = evaluate_batch(
            &batch,
            "b1",
            &policy_reject,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        );
        match res_reject {
            Err(CoreError::BatchRejected { reasons }) => assert_eq!(reasons, vec!["BELOW_K"]),
            other => panic!("Expected BatchRejected, got {other:?}"),
        }

        // Case 2: QUARANTINE action
        // 5 rows of class A (admissible by short-circuit), 1 row of class B (below k)
        let policy_quar = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ALL_OR_NOTHING",
            "QUARANTINE",
        ))
        .unwrap();
        let batch_mixed = create_test_batch(
            &[Some(20), Some(20), Some(20), Some(20), Some(20), Some(99)],
            &[
                Some("Z1"),
                Some("Z1"),
                Some("Z1"),
                Some("Z1"),
                Some("Z1"),
                Some("Z9"),
            ],
            &["d1", "d2", "d3", "d4", "d5", "d6"],
        );

        let plan_quar = evaluate_batch(
            &batch_mixed,
            "b1",
            &policy_quar,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan_quar.verdict, "QUARANTINED");
        assert_eq!(plan_quar.counts.admitted, 0);
        assert_eq!(plan_quar.counts.quarantined, 6);
        assert_eq!(plan_quar.counts.all_or_nothing, 5);
        assert_eq!(plan_quar.counts.below_k, 1);
        assert!(plan_quar.admitted.is_none());
        assert!(plan_quar.quarantined.is_some());
        assert_eq!(plan_quar.quarantined.as_ref().unwrap().num_rows(), 6);
    }

    #[test]
    fn test_dual_execution_paths_equivalence_llr_gate_005() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            3,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);

        // Diverse batch with multiple classes
        let batch = create_test_batch(
            &[Some(20), Some(30), Some(20), Some(20), Some(30), Some(40)],
            &[
                Some("Z1"),
                Some("Z2"),
                Some("Z1"),
                Some("Z1"),
                Some("Z2"),
                Some("Z3"),
            ],
            &["d1", "d2", "d3", "d4", "d5", "d6"],
        );

        let opts_small = EvalOptions {
            path: ExecutionPath::Small,
            ..Default::default()
        };
        let opts_large = EvalOptions {
            path: ExecutionPath::Large,
            ..Default::default()
        };

        let plan_small = evaluate_batch(
            &batch,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &opts_small,
        )
        .unwrap();
        let plan_large = evaluate_batch(
            &batch,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &opts_large,
        )
        .unwrap();

        assert_eq!(plan_small.row_verdict, plan_large.row_verdict);
        assert_eq!(plan_small.row_reason, plan_large.row_reason);
        assert_eq!(plan_small.verdict, plan_large.verdict);
        assert_eq!(plan_small.counts, plan_large.counts);
        assert_eq!(plan_small.deltas, plan_large.deltas);
        assert_eq!(plan_small.quarantine_deltas, plan_large.quarantine_deltas);
    }

    #[test]
    fn test_quarantine_augmented_audit_columns_aeg_qua_002() {
        let policy = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);

        let batch = create_test_batch(&[Some(25)], &[Some("02138")], &["cardio"]);
        let audit_key = [7u8; 32];
        let plan = evaluate_batch(
            &batch,
            "batch-42",
            &policy,
            "pol_hash_abc",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            Some(&audit_key),
            &EvalOptions::default(),
        )
        .unwrap();

        let q_batch = plan.quarantined.expect("quarantined batch must be present");
        let q_schema = q_batch.schema();

        assert!(q_schema.field_with_name("_aegis_row_id").is_ok());
        assert!(q_schema.field_with_name("_aegis_batch_id").is_ok());
        assert!(q_schema.field_with_name("_aegis_policy_hash").is_ok());
        assert!(q_schema.field_with_name("_aegis_reason").is_ok());
        assert!(q_schema.field_with_name("_aegis_quarantined_at").is_ok());
        assert!(q_schema.field_with_name("_aegis_class_id").is_ok());
        assert!(q_schema.field_with_name("_aegis_state").is_ok());
        assert!(q_schema.field_with_name("_aegis_released_at").is_ok());
        assert!(q_schema.field_with_name("_aegis_release_batch_id").is_ok());

        // Verify values
        let row_id_col = q_batch
            .column_by_name("_aegis_row_id")
            .unwrap()
            .as_string::<i32>();
        assert_eq!(row_id_col.value(0), "batch-42:0");

        let reason_col = q_batch
            .column_by_name("_aegis_reason")
            .unwrap()
            .as_string::<i32>();
        assert_eq!(reason_col.value(0), "BELOW_K");

        let state_col = q_batch
            .column_by_name("_aegis_state")
            .unwrap()
            .as_string::<i32>();
        assert_eq!(state_col.value(0), "QUARANTINED");

        let class_id_col = q_batch
            .column_by_name("_aegis_class_id")
            .unwrap()
            .as_string::<i32>();
        assert_eq!(class_id_col.value(0).len(), 32); // 32 hex chars
    }

    #[test]
    fn test_entity_model_gate_evaluation() {
        let policy = parse_and_validate_policy(&sample_entity_policy_json(3)).unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new_entity(vec![0, 1], 1024 * 1024);

        // 5 encounters of the SAME patient "ent-1"
        // Candidate distinct count is 1 < 3 -> quarantined with BELOW_K!
        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int64, true),
            Field::new("zip", DataType::Utf8, true),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("ingested_at", DataType::Utf8, false),
            Field::new("patient_token", DataType::Utf8, false),
        ]));
        let batch_same = RecordBatch::try_new(
            schema.clone(),
            vec![
                Arc::new(Int64Array::from(vec![30, 30, 30, 30, 30])) as ArrayRef,
                Arc::new(StringArray::from(vec!["Z1", "Z1", "Z1", "Z1", "Z1"])) as ArrayRef,
                Arc::new(StringArray::from(vec!["d1", "d2", "d3", "d4", "d5"])) as ArrayRef,
                Arc::new(StringArray::from(vec!["t", "t", "t", "t", "t"])) as ArrayRef,
                Arc::new(StringArray::from(vec![
                    "ent-1", "ent-1", "ent-1", "ent-1", "ent-1",
                ])) as ArrayRef,
            ],
        )
        .unwrap();

        let plan_same = evaluate_batch(
            &batch_same,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan_same.verdict, "QUARANTINED");
        assert_eq!(plan_same.counts.below_k, 5);

        // 3 encounters of DISTINCT patients "ent-1", "ent-2", "ent-3"
        // Distinct count = 3 >= 3 -> admitted by short-circuit!
        let batch_distinct = RecordBatch::try_new(
            schema,
            vec![
                Arc::new(Int64Array::from(vec![30, 30, 30])) as ArrayRef,
                Arc::new(StringArray::from(vec!["Z1", "Z1", "Z1"])) as ArrayRef,
                Arc::new(StringArray::from(vec!["d1", "d2", "d3"])) as ArrayRef,
                Arc::new(StringArray::from(vec!["t", "t", "t"])) as ArrayRef,
                Arc::new(StringArray::from(vec!["ent-1", "ent-2", "ent-3"])) as ArrayRef,
            ],
        )
        .unwrap();

        let plan_dist = evaluate_batch(
            &batch_distinct,
            "b2",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();
        assert_eq!(plan_dist.verdict, "APPROVED");
        assert_eq!(plan_dist.counts.admitted, 3);
        assert_eq!(plan_dist.stage_stats.short_circuit, 1);
    }

    #[test]
    fn test_scenario_s12_fixpoint_anchor_removal() {
        // Scenario S12: Class of 5 candidates, 1 removed by an anchor rule
        // Remaining 4 evaluated against history, not admitted by short-circuit (k=5)
        let policy = parse_and_validate_policy(&sample_policy_json(
            5,
            "ENFORCE",
            "ROW_LEVEL_SPLIT",
            "QUARANTINE",
        ))
        .unwrap();
        let dicts = vec![Dictionary::new(), Dictionary::new()];
        let trie = Trie::new(vec![0, 1], 1024 * 1024);

        // 5 rows: row 0 has null age (anchor missing!), rows 1..4 have age 30
        let batch = create_test_batch(
            &[None, Some(30), Some(30), Some(30), Some(30)],
            &[Some("Z1"), Some("Z1"), Some("Z1"), Some("Z1"), Some("Z1")],
            &["d0", "d1", "d2", "d3", "d4"],
        );

        let plan = evaluate_batch(
            &batch,
            "b1",
            &policy,
            "hash",
            &dicts,
            &trie,
            None,
            1,
            "w1",
            false,
            None,
            &EvalOptions::default(),
        )
        .unwrap();

        // Row 0 is quarantined with MISSING_ANCHOR
        assert_eq!(plan.row_verdict[0], RowVerdict::Quarantined as u8);
        assert_eq!(plan.row_reason[0], RowReason::MissingAnchor as u8);

        // Remaining 4 rows are NOT admitted by short circuit (4 < 5) and history is 0 -> BELOW_K!
        for i in 1..5 {
            assert_eq!(plan.row_verdict[i], RowVerdict::Quarantined as u8);
            assert_eq!(plan.row_reason[i], RowReason::BelowK as u8);
        }
        assert_eq!(plan.counts.quarantined, 5);
        assert_eq!(plan.counts.missing_anchor, 1);
        assert_eq!(plan.counts.below_k, 4);
    }
}

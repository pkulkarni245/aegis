//! Policy structures, validation, policy hash, and schema signature.

use serde::{Deserialize, Deserializer, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, HashSet};

use crate::error::CoreError;

/// Declared quasi-identifier types in the policy.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum QiType {
    String,
    Integer,
    Float,
    Decimal,
    Date,
    Timestamp,
    Boolean,
}

impl QiType {
    /// Whether this type can participate in Stage 1 spatial bounds.
    pub fn is_stage1_eligible(&self) -> bool {
        !matches!(self, QiType::String)
    }
}

/// Case folding rule for string normalization.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum CaseFoldMode {
    Fold,
    Preserve,
}

/// Unicode normalization mode.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UnicodeNormMode {
    Nfc,
    Nfkc,
}

/// Normalization configuration for quasi-identifiers.
#[derive(Clone, Debug, Default, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct NormalizeConfig {
    #[serde(default)]
    pub case: Option<CaseFoldMode>,
    #[serde(default)]
    pub unicode: Option<UnicodeNormMode>,
    #[serde(default)]
    pub collapse_whitespace: Option<bool>,
    #[serde(default)]
    pub zero_pad: Option<usize>,
}

/// Truncation unit for dates and timestamps.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TruncateUnit {
    Hour,
    Day,
    Month,
    Quarter,
    Year,
}

/// Code limit specification for top-coding or bottom-coding.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CodeLimit {
    pub at: f64,
}

/// Handling of unmapped values in a value map.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum UnmappedAction {
    #[serde(rename = "OUT_OF_DOMAIN")]
    OutOfDomain,
    #[serde(rename = "keep")]
    Keep,
}

/// Generalization configuration for a quasi-identifier.
#[derive(Clone, Debug, Default, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GeneralizeConfig {
    #[serde(default)]
    pub bin_width: Option<f64>,
    #[serde(default)]
    pub origin: Option<f64>,
    #[serde(default)]
    pub edges: Option<Vec<f64>>,
    #[serde(default)]
    pub round_decimals: Option<u32>,
    #[serde(default)]
    pub top_code: Option<CodeLimit>,
    #[serde(default)]
    pub bottom_code: Option<CodeLimit>,
    #[serde(default)]
    pub truncate: Option<TruncateUnit>,
    #[serde(default)]
    pub prefix: Option<usize>,
    #[serde(default)]
    pub value_map: Option<BTreeMap<String, String>>,
    #[serde(default)]
    pub unmapped: Option<UnmappedAction>,
}

/// A quasi-identifier declaration.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QuasiIdentifier {
    pub column: String,
    #[serde(rename = "type", deserialize_with = "deserialize_qi_type")]
    pub qi_type: QiType,
    #[serde(default)]
    pub normalize: Option<NormalizeConfig>,
    #[serde(default)]
    pub generalize: Option<GeneralizeConfig>,
    #[serde(default)]
    pub decimal_scale: Option<u8>,
}

fn deserialize_qi_type<'de, D>(deserializer: D) -> Result<QiType, D::Error>
where
    D: Deserializer<'de>,
{
    let s = String::deserialize(deserializer)?;
    match s.to_lowercase().as_str() {
        "string" => Ok(QiType::String),
        "integer" => Ok(QiType::Integer),
        "float" => Ok(QiType::Float),
        "decimal" => Ok(QiType::Decimal),
        "date" => Ok(QiType::Date),
        "timestamp" => Ok(QiType::Timestamp),
        "boolean" => Ok(QiType::Boolean),
        _ => Err(serde::de::Error::custom(format!("Unknown qi_type: {s}"))),
    }
}

/// Identifier form.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum IdentifierForm {
    #[serde(rename = "DIRECT_REMOVED")]
    DirectRemoved,
    #[serde(rename = "REMOVED")]
    Removed,
    #[serde(rename = "MASKED")]
    Masked,
    #[serde(rename = "KEYED_TOKEN")]
    KeyedToken,
    #[serde(rename = "UNKEYED_HASH")]
    UnkeyedHash,
}

/// Token format definition.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TokenFormat {
    #[serde(default)]
    pub regex: Option<String>,
    #[serde(default)]
    pub prefix: Option<String>,
    #[serde(default)]
    pub length: Option<usize>,
    #[serde(default)]
    pub alphabet: Option<String>,
}

/// Raw pattern check configuration.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(untagged)]
pub enum RawPatternsOption {
    Mode(String),
    Custom(Vec<serde_json::Value>),
}

/// Handling of masked identifiers.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum MaskedHandling {
    #[serde(rename = "QUASI_IDENTIFIER")]
    QuasiIdentifier,
    #[serde(rename = "IGNORE")]
    Ignore,
}

/// Identifier column declaration.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Identifier {
    pub column: String,
    pub form: IdentifierForm,
    #[serde(default)]
    pub subject: Option<serde_json::Value>,
    #[serde(default)]
    pub format: Option<TokenFormat>,
    #[serde(default)]
    pub tokenizer: Option<String>,
    #[serde(default)]
    pub key_custodian: Option<String>,
    #[serde(default)]
    pub attested_by: Option<String>,
    #[serde(default)]
    pub attested_at: Option<String>,
    #[serde(default)]
    pub raw_patterns: Option<RawPatternsOption>,
    #[serde(default)]
    pub justification: Option<String>,
    #[serde(default)]
    pub masked_handling: Option<MaskedHandling>,
}

/// Table storage configuration.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TableConfig {
    pub adapter: String,
    pub name: String,
    #[serde(default)]
    pub database: Option<String>,
    #[serde(default)]
    pub schema: Option<String>,
    #[serde(default)]
    pub uri: Option<String>,
}

/// Enforcement configuration.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EnforcementConfig {
    #[serde(default)]
    pub approved_by: Option<String>,
    #[serde(default)]
    pub approved_at: Option<String>,
    #[serde(default = "default_true")]
    pub strict_enforcement: bool,
    #[serde(default)]
    pub require_persistent_audit_key: bool,
}

impl Default for EnforcementConfig {
    fn default() -> Self {
        Self {
            approved_by: None,
            approved_at: None,
            strict_enforcement: true,
            require_persistent_audit_key: false,
        }
    }
}

/// Optional Shannon entropy l-diversity configuration.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LDiversityConfig {
    pub min_l: f64,
    #[serde(default = "default_l_mode")]
    pub mode: String,
}

fn default_l_mode() -> String {
    "WARN".to_string()
}

fn default_true() -> bool {
    true
}

/// Operating mode.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum OperatingMode {
    #[serde(rename = "SHADOW")]
    Shadow,
    #[serde(rename = "ENFORCE")]
    Enforce,
}

/// Subject model.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum SubjectModel {
    #[serde(rename = "ENTITY")]
    Entity,
    #[serde(rename = "EVENT")]
    Event,
}

/// Event attestation metadata.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventAttestation {
    pub attested_by: String,
    pub attested_at: String,
    pub reason: String,
}

/// Cross-check configuration for Stage 1.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CrossCheckConfig {
    pub mode: String,
    #[serde(default)]
    pub rate: Option<f64>,
}

impl Default for CrossCheckConfig {
    fn default() -> Self {
        Self {
            mode: "off".to_string(),
            rate: None,
        }
    }
}

/// Stage 1 configuration.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Stage1Config {
    #[serde(default)]
    pub enabled: bool,
    #[serde(default)]
    pub cliques: Vec<Vec<String>>,
    #[serde(default)]
    pub cross_check: CrossCheckConfig,
    #[serde(default)]
    pub cluster_writes: bool,
    #[serde(default = "default_refresh_seconds")]
    pub refresh_seconds: f64,
    #[serde(default = "default_refresh_commits")]
    pub refresh_commits: u64,
}

impl Default for Stage1Config {
    fn default() -> Self {
        Self {
            enabled: false,
            cliques: Vec::new(),
            cross_check: CrossCheckConfig::default(),
            cluster_writes: false,
            refresh_seconds: 60.0,
            refresh_commits: 100,
        }
    }
}

fn default_refresh_seconds() -> f64 {
    60.0
}

fn default_refresh_commits() -> u64 {
    100
}

/// Resource limits.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LimitsConfig {
    pub max_memory_mb: usize,
    pub spool_max_mb: usize,
}

impl Default for LimitsConfig {
    fn default() -> Self {
        Self {
            max_memory_mb: 512,
            spool_max_mb: 4096,
        }
    }
}

/// Snapshot scheduling configuration.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SnapshotConfig {
    pub interval_seconds: u64,
    pub every_admitted_rows: u64,
}

impl Default for SnapshotConfig {
    fn default() -> Self {
        Self {
            interval_seconds: 60,
            every_admitted_rows: 100_000,
        }
    }
}

/// Reconciler configuration.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ReconcilerConfig {
    pub period_seconds: f64,
}

impl Default for ReconcilerConfig {
    fn default() -> Self {
        Self {
            period_seconds: 5.0,
        }
    }
}

/// Quarantine table configuration.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct QuarantineConfig {
    pub mode: String,
    pub namespace: String,
    pub retention_days: u32,
    #[serde(default)]
    pub encrypted_raw_vault: bool,
    #[serde(default = "default_vault_window_hours")]
    pub vault_window_hours: u32,
}

fn default_vault_window_hours() -> u32 {
    24
}

impl Default for QuarantineConfig {
    fn default() -> Self {
        Self {
            mode: "AUGMENTED".to_string(),
            namespace: "aegis_quarantine".to_string(),
            retention_days: 90,
            encrypted_raw_vault: false,
            vault_window_hours: 24,
        }
    }
}

fn default_deletion_consistency() -> String {
    "STRICT".to_string()
}

/// Provenance diversity configuration per AEG-ADV-003.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProvenanceConfig {
    pub column: String,
    pub min_distinct_sources: usize,
}

/// Burst detection configuration per AEG-ADV-004.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BurstConfig {
    pub source_column: String,
    pub window_seconds: f64,
    pub max_z_score: f64,
    #[serde(default = "default_burst_min_samples")]
    pub min_samples: usize,
}

fn default_burst_min_samples() -> usize {
    3
}

/// Top-level Aegis Policy specification.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    pub policy_version: String,
    pub status: String,
    pub table: TableConfig,
    pub integration_mode: String,
    pub mode: OperatingMode,
    #[serde(default)]
    pub enforcement: EnforcementConfig,
    pub k: u32,
    #[serde(default)]
    pub l_diversity: Option<LDiversityConfig>,
    #[serde(default)]
    pub epoch: Option<u64>,
    pub subject_model: SubjectModel,
    #[serde(default)]
    pub entity_key: Option<String>,
    #[serde(default)]
    pub event_attestation: Option<EventAttestation>,
    pub quasi_identifiers: Vec<QuasiIdentifier>,
    #[serde(default)]
    pub anchors: Vec<String>,
    pub identifiers: Vec<Identifier>,
    pub operational_columns: Vec<String>,
    pub sensitive_columns: Vec<String>,
    #[serde(default = "default_transaction_mode")]
    pub transaction_mode: String,
    #[serde(default = "default_all_or_nothing_action")]
    pub all_or_nothing_action: String,
    #[serde(default)]
    pub quarantine: QuarantineConfig,
    #[serde(default = "default_deletion_consistency")]
    pub deletion_consistency: String,
    #[serde(default)]
    pub max_lag_seconds: Option<u64>,
    #[serde(default)]
    pub stage1: Stage1Config,
    #[serde(default)]
    pub limits: LimitsConfig,
    #[serde(default)]
    pub snapshot: SnapshotConfig,
    #[serde(default)]
    pub reconciler: Option<ReconcilerConfig>,
    #[serde(default)]
    pub monitor: Option<BTreeMap<String, serde_json::Value>>,
    #[serde(default)]
    pub provenance: Option<ProvenanceConfig>,
    #[serde(default)]
    pub burst: Option<BurstConfig>,
}

fn default_transaction_mode() -> String {
    "ROW_LEVEL_SPLIT".to_string()
}

fn default_all_or_nothing_action() -> String {
    "QUARANTINE".to_string()
}

/// Recursively sort JSON object keys to produce canonical JSON representation.
pub fn canonicalize_json(val: &serde_json::Value) -> serde_json::Value {
    match val {
        serde_json::Value::Object(map) => {
            let mut sorted = BTreeMap::new();
            for (k, v) in map {
                sorted.insert(k.clone(), canonicalize_json(v));
            }
            serde_json::to_value(sorted).unwrap()
        }
        serde_json::Value::Array(arr) => {
            let sorted: Vec<serde_json::Value> = arr.iter().map(canonicalize_json).collect();
            serde_json::Value::Array(sorted)
        }
        other => other.clone(),
    }
}

/// Compute canonical JSON string with sorted keys and no insignificant whitespace.
pub fn to_canonical_json_string(val: &serde_json::Value) -> String {
    let canonical = canonicalize_json(val);
    serde_json::to_string(&canonical).unwrap()
}

/// Compute SHA-256 policy hash over canonical JSON representation (LLR-POL-002).
pub fn compute_policy_hash(policy_json: &str) -> Result<String, CoreError> {
    let val: serde_json::Value = serde_json::from_str(policy_json)
        .map_err(|e| CoreError::PolicyInvalid(vec![format!("JSON parse error: {e}")]))?;
    let canonical_str = to_canonical_json_string(&val);
    let mut hasher = Sha256::new();
    hasher.update(canonical_str.as_bytes());
    Ok(format!("{:x}", hasher.finalize()))
}

/// Compute schema signature (class-key fingerprint, LLR-POL-003, AEG-SCH-003).
/// Converts bytes to lowercase hex string.
pub fn to_hex(bytes: &[u8]) -> String {
    const HEX_CHARS: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX_CHARS[(b >> 4) as usize] as char);
        out.push(HEX_CHARS[(b & 0x0f) as usize] as char);
    }
    out
}

/// Compute raw 32-byte SHA-256 schema signature (class-key fingerprint, LLR-POL-003, AEG-SCH-003).
pub fn compute_schema_signature_bytes(policy: &Policy) -> [u8; 32] {
    let subject_model = match policy.subject_model {
        SubjectModel::Entity => "ENTITY",
        SubjectModel::Event => "EVENT",
    };
    let entity_key = policy.entity_key.as_deref();

    let mut qis_repr = Vec::new();
    for qi in &policy.quasi_identifiers {
        let qi_val = serde_json::json!({
            "column": qi.column,
            "type": format!("{:?}", qi.qi_type).to_lowercase(),
            "normalize": qi.normalize,
            "generalize": qi.generalize,
        });
        qis_repr.push(qi_val);
    }

    let sig_structure = serde_json::json!([subject_model, entity_key, qis_repr]);

    let canonical_str = to_canonical_json_string(&sig_structure);
    let mut hasher = Sha256::new();
    hasher.update(canonical_str.as_bytes());
    hasher.finalize().into()
}

/// Compute schema signature as lowercase hex string (class-key fingerprint, LLR-POL-003, AEG-SCH-003).
/// SHA-256 over canonical JSON of `[subject_model, entity_key, [ {column, type, normalize, generalize} for each QI in policy order ]]`.
pub fn compute_schema_signature(policy: &Policy) -> String {
    let bytes = compute_schema_signature_bytes(policy);
    to_hex(&bytes)
}

/// Perform semantic validation of an Aegis Policy per LLR-POL-001.
pub fn validate_policy_semantics(policy: &Policy) -> Result<(), CoreError> {
    let mut errors = Vec::new();

    // 1. k >= 2
    if policy.k < 2 {
        errors.push("k: must be at least 2".to_string());
    }

    // 1b. l_diversity validation
    if let Some(ld) = &policy.l_diversity {
        if ld.min_l < 1.0 {
            errors.push("l_diversity.min_l: must be >= 1.0".to_string());
        }
        let m = ld.mode.to_ascii_uppercase();
        if m != "WARN" && m != "ENFORCE" {
            errors.push("l_diversity.mode: must be 'WARN' or 'ENFORCE'".to_string());
        }
        if policy.sensitive_columns.is_empty() {
            errors.push(
                "l_diversity: requires at least one column declared in sensitive_columns"
                    .to_string(),
            );
        }
    }

    // 1c. vault_window_hours >= 1
    if policy.quarantine.vault_window_hours == 0 {
        errors.push("quarantine.vault_window_hours: must be >= 1".to_string());
    }

    // 2. Column classification disjointness and completeness
    // Every column must appear in exactly one of: quasi_identifiers, identifiers, operational, sensitive
    // Exception: MASKED identifier with masked_handling: QUASI_IDENTIFIER MUST also appear in quasi_identifiers
    let mut qi_cols = HashSet::new();
    for qi in &policy.quasi_identifiers {
        if !qi_cols.insert(&qi.column) {
            errors.push(format!(
                "quasi_identifiers: duplicate column '{}'",
                qi.column
            ));
        }
    }

    let mut id_cols = HashSet::new();
    let mut masked_qi_cols = HashSet::new();
    for id in &policy.identifiers {
        if !id_cols.insert(&id.column) {
            errors.push(format!("identifiers: duplicate column '{}'", id.column));
        }
        if id.form == IdentifierForm::Masked
            && id.masked_handling == Some(MaskedHandling::QuasiIdentifier)
        {
            masked_qi_cols.insert(&id.column);
        }
    }

    let mut op_cols = HashSet::new();
    for col in &policy.operational_columns {
        if !op_cols.insert(col) {
            errors.push(format!("operational_columns: duplicate column '{col}'"));
        }
    }

    let mut sens_cols = HashSet::new();
    for col in &policy.sensitive_columns {
        if !sens_cols.insert(col) {
            errors.push(format!("sensitive_columns: duplicate column '{col}'"));
        }
    }

    // Check overlaps
    for col in &qi_cols {
        if id_cols.contains(*col) && !masked_qi_cols.contains(*col) {
            errors.push(format!("column '{col}' is declared as both quasi_identifier and identifier without masked_handling: QUASI_IDENTIFIER"));
        }
        if op_cols.contains(*col) {
            errors.push(format!(
                "column '{col}' is declared as both quasi_identifier and operational_column"
            ));
        }
        if sens_cols.contains(*col) {
            errors.push(format!(
                "column '{col}' is declared as both quasi_identifier and sensitive_column"
            ));
        }
    }

    for col in &id_cols {
        if op_cols.contains(*col) {
            errors.push(format!(
                "column '{col}' is declared as both identifier and operational_column"
            ));
        }
        if sens_cols.contains(*col) {
            errors.push(format!(
                "column '{col}' is declared as both identifier and sensitive_column"
            ));
        }
    }

    for col in &op_cols {
        if sens_cols.contains(*col) {
            errors.push(format!(
                "column '{col}' is declared as both operational_column and sensitive_column"
            ));
        }
    }

    // Masked identifier with QUASI_IDENTIFIER must appear in quasi_identifiers
    for col in &masked_qi_cols {
        if !qi_cols.contains(*col) {
            errors.push(format!("masked identifier '{col}' with masked_handling: QUASI_IDENTIFIER must be declared in quasi_identifiers"));
        }
    }

    // 3. Subject model checks
    match policy.subject_model {
        SubjectModel::Entity => match &policy.entity_key {
            None => {
                errors
                    .push("subject_model: ENTITY requires entity_key to be specified".to_string());
            }
            Some(ek) => {
                if !id_cols.contains(ek) {
                    errors.push(format!("entity_key '{ek}' must be declared in identifiers"));
                }
                if qi_cols.contains(ek) && !masked_qi_cols.contains(ek) {
                    errors.push(format!("entity_key '{ek}' cannot be a quasi_identifier"));
                }
            }
        },
        SubjectModel::Event => {
            if policy.event_attestation.is_none() {
                errors.push("subject_model: EVENT requires event_attestation".to_string());
            }
        }
    }

    // 4. Operating mode and enforcement approval
    if policy.mode == OperatingMode::Enforce {
        if policy.status != "approved" {
            errors.push("mode: ENFORCE requires status to be 'approved'".to_string());
        }
        if policy
            .enforcement
            .approved_by
            .as_deref()
            .unwrap_or("")
            .trim()
            .is_empty()
        {
            errors.push("enforcement: approved_by is required in ENFORCE mode".to_string());
        }
        if policy
            .enforcement
            .approved_at
            .as_deref()
            .unwrap_or("")
            .trim()
            .is_empty()
        {
            errors.push("enforcement: approved_at is required in ENFORCE mode".to_string());
        }
    }

    // 5. Integration mode MONITOR requires SHADOW
    if policy.integration_mode == "MONITOR" && policy.mode != OperatingMode::Shadow {
        errors.push("integration_mode: MONITOR requires mode to be 'SHADOW'".to_string());
    }

    // 6. Stage 1 Cliques:
    // Cliques reference only Stage-1-eligible QIs, have 1-3 members, and cover every eligible QI
    let eligible_qis: HashSet<&str> = policy
        .quasi_identifiers
        .iter()
        .filter(|qi| qi.qi_type.is_stage1_eligible())
        .map(|qi| qi.column.as_str())
        .collect();

    let mut covered_eligible = HashSet::new();
    for (i, clique) in policy.stage1.cliques.iter().enumerate() {
        if clique.is_empty() || clique.len() > 3 {
            errors.push(format!(
                "stage1.cliques[{i}]: must contain 1 to 3 members (has {})",
                clique.len()
            ));
        }
        for member in clique {
            if !eligible_qis.contains(member.as_str()) {
                errors.push(format!("stage1.cliques[{i}]: member '{member}' is not an eligible Stage 1 QI (non-string QI)"));
            } else {
                covered_eligible.insert(member.as_str());
            }
        }
    }

    if policy.stage1.enabled {
        for eligible in &eligible_qis {
            if !covered_eligible.contains(eligible) {
                errors.push(format!(
                    "stage1.cliques: eligible QI '{eligible}' is not covered by any clique"
                ));
            }
        }
    }

    // 7. Generalization parameter well-formedness
    for qi in &policy.quasi_identifiers {
        if let Some(gen) = &qi.generalize {
            if let Some(w) = gen.bin_width {
                if w <= 0.0 {
                    errors.push(format!(
                        "quasi_identifiers.{}.generalize: bin_width must be > 0",
                        qi.column
                    ));
                }
            }
            if let Some(edges) = &gen.edges {
                if edges.len() < 2 {
                    errors.push(format!(
                        "quasi_identifiers.{}.generalize: edges must have at least 2 entries",
                        qi.column
                    ));
                }
                for window in edges.windows(2) {
                    if window[0] >= window[1] {
                        errors.push(format!(
                            "quasi_identifiers.{}.generalize: edges must be strictly increasing",
                            qi.column
                        ));
                        break;
                    }
                }
            }
            if let (Some(top), Some(bottom)) = (&gen.top_code, &gen.bottom_code) {
                if top.at <= bottom.at {
                    errors.push(format!("quasi_identifiers.{}.generalize: top_code ({}) must be strictly greater than bottom_code ({})", qi.column, top.at, bottom.at));
                }
            }
            if let Some(p) = gen.prefix {
                if p == 0 {
                    errors.push(format!(
                        "quasi_identifiers.{}.generalize: prefix must be >= 1",
                        qi.column
                    ));
                }
            }
        }
    }

    // 8. Raw patterns: "none" requires justification
    for id in &policy.identifiers {
        if let Some(RawPatternsOption::Mode(mode)) = &id.raw_patterns {
            if mode == "none" && id.justification.as_deref().unwrap_or("").trim().is_empty() {
                errors.push(format!(
                    "identifiers.{}.raw_patterns: 'none' requires justification",
                    id.column
                ));
            }
        }
    }

    // 9. Anchors must be declared quasi-identifiers
    for anchor in &policy.anchors {
        if !qi_cols.contains(anchor) {
            errors.push(format!(
                "anchors: '{anchor}' is not declared in quasi_identifiers"
            ));
        }
    }

    // 10. Provenance validation (AEG-ADV-003)
    if let Some(prov) = &policy.provenance {
        if prov.min_distinct_sources < 2 {
            errors.push("provenance.min_distinct_sources: must be at least 2".to_string());
        }
        if !op_cols.contains(&prov.column)
            && !id_cols.contains(&prov.column)
            && !qi_cols.contains(&prov.column)
            && !sens_cols.contains(&prov.column)
        {
            errors.push(format!(
                "provenance.column: '{}' must be a declared column in the policy",
                prov.column
            ));
        }
    }

    // 11. Burst detection validation (AEG-ADV-004)
    if let Some(burst) = &policy.burst {
        if burst.window_seconds <= 0.0 {
            errors.push("burst.window_seconds: must be > 0".to_string());
        }
        if burst.max_z_score <= 0.0 {
            errors.push("burst.max_z_score: must be > 0".to_string());
        }
        if !op_cols.contains(&burst.source_column)
            && !id_cols.contains(&burst.source_column)
            && !qi_cols.contains(&burst.source_column)
            && !sens_cols.contains(&burst.source_column)
        {
            errors.push(format!(
                "burst.source_column: '{}' must be a declared column in the policy",
                burst.source_column
            ));
        }
    }

    if errors.is_empty() {
        Ok(())
    } else {
        Err(CoreError::PolicyInvalid(errors))
    }
}

/// Parse and semantically validate policy JSON string.
pub fn parse_and_validate_policy(policy_json: &str) -> Result<Policy, CoreError> {
    let policy: Policy = serde_json::from_str(policy_json)
        .map_err(|e| CoreError::PolicyInvalid(vec![format!("JSON deserialize error: {e}")]))?;
    validate_policy_semantics(&policy)?;
    Ok(policy)
}

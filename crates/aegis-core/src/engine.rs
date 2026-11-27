//! Engine core: owns state, locks, build, snapshot, spool, degraded mode, and apply.
//! (AEG-GATE-002, AEG-CON-003, LLR-ENG-001..006, LLR-SNP-001..003, LLR-SPL-001..005).

use std::collections::{BTreeMap, HashSet};
use std::fs;
use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use arrow_array::cast::AsArray;
use arrow_array::{Array, ArrayRef, RecordBatch};
use arrow_schema::Schema;
use chrono::Utc;
use hashbrown::HashMap;
use parking_lot::RwLock;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use smallvec::SmallVec;

use crate::build::{BaselineReport, Stage2Builder};
use crate::class_key::{compute_class_id, encode_canonical_class_bytes, ClassKey};
use crate::dictionary::Dictionary;
use crate::error::CoreError;
use crate::gate::{EvalOptions, EvaluationPlan, GateEvaluator, QuarantineDelta};
use crate::generalize::generalize_value;
use crate::ingest::ingest_array_column;
use crate::normalize::normalize_value;
use crate::output::values_to_arrow_array;
use crate::policy::{compute_policy_hash, compute_schema_signature, to_hex, Policy, SubjectModel};
use crate::stage1::{morton_encode, Stage1Index};
use crate::trie::Trie;
use crate::value::Value;
use crate::vault::{decrypt_vault_entry, VaultContext};

/// Magic bytes for snapshot file header.
pub const SNAPSHOT_MAGIC: &[u8; 8] = b"AEGISSNP";
/// Magic bytes for spool file header.
pub const SPOOL_MAGIC: &[u8; 8] = b"AEGISSPL";
/// Snapshot format version (LE u16).
pub const SNAPSHOT_FORMAT_VERSION: u16 = 1;
/// Spool format version (LE u16).
pub const SPOOL_FORMAT_VERSION: u16 = 1;

fn from_hex_32(s: &str) -> Option<[u8; 32]> {
    if s.len() != 64 {
        return None;
    }
    let mut out = [0u8; 32];
    for i in 0..32 {
        out[i] = u8::from_str_radix(&s[i * 2..i * 2 + 2], 16).ok()?;
    }
    Some(out)
}

/// Quarantined class tracking in the engine quarantine index.
#[derive(Clone, Debug, PartialEq, Default, Serialize, Deserialize)]
pub struct QuarantinedClass {
    pub class_id: String,
    pub row_count: u32,
    pub entities: SmallVec<[u128; 4]>,
    pub row_ids: Vec<String>,
}

impl QuarantinedClass {
    pub fn remove_rows(&mut self, row_ids: &[String]) -> usize {
        let set: hashbrown::HashSet<&str> = row_ids.iter().map(|s| s.as_str()).collect();
        let orig_len = self.row_ids.len();
        self.row_ids.retain(|r| !set.contains(r.as_str()));
        let removed = orig_len - self.row_ids.len();
        self.row_count = self.row_count.saturating_sub(removed as u32);
        removed
    }
}

/// Quarantine index tracking quarantined classes and rows (LLR-ENG-001, AEG-QUA-003).
#[derive(Clone, Debug, PartialEq, Default, Serialize, Deserialize)]
pub struct QuarantineIndex {
    pub classes: HashMap<ClassKey, QuarantinedClass>,
    pub class_id_to_key: HashMap<String, ClassKey>,
}

impl QuarantineIndex {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn add_delta(&mut self, delta: &QuarantineDelta, class_id: String) {
        let entry = self
            .classes
            .entry(delta.class_key.clone())
            .or_insert_with(|| QuarantinedClass {
                class_id: class_id.clone(),
                row_count: 0,
                entities: SmallVec::new(),
                row_ids: Vec::new(),
            });
        for &ent in &delta.entities {
            if !entry.entities.contains(&ent) {
                entry.entities.push(ent);
            }
        }
        if delta.row_ids.is_empty() {
            entry.row_count += delta.rows;
        } else {
            for rid in &delta.row_ids {
                if !entry.row_ids.contains(rid) {
                    entry.row_ids.push(rid.clone());
                    entry.row_count += 1;
                }
            }
        }
        self.class_id_to_key
            .insert(class_id, delta.class_key.clone());
    }

    pub fn remove_class_by_id(&mut self, class_id: &str) -> Option<QuarantinedClass> {
        if let Some(ck) = self.class_id_to_key.remove(class_id) {
            self.classes.remove(&ck)
        } else {
            None
        }
    }

    pub fn remove_class(&mut self, class_key: &ClassKey) -> Option<QuarantinedClass> {
        if let Some(qc) = self.classes.remove(class_key) {
            self.class_id_to_key.remove(&qc.class_id);
            Some(qc)
        } else {
            None
        }
    }

    pub fn remove_rows_for_class(&mut self, class_id: &str, row_ids: &[String]) -> usize {
        if let Some(ck) = self.class_id_to_key.get(class_id) {
            if let Some(qc) = self.classes.get_mut(ck) {
                let removed = qc.remove_rows(row_ids);
                if qc.row_count == 0 || qc.row_ids.is_empty() {
                    let ck_clone = ck.clone();
                    self.classes.remove(&ck_clone);
                    self.class_id_to_key.remove(class_id);
                }
                return removed;
            }
        }
        0
    }

    pub fn has_class(&self, class_key: &ClassKey) -> bool {
        self.classes.contains_key(class_key)
    }

    pub fn get_class_id(&self, class_key: &ClassKey) -> Option<&str> {
        self.classes.get(class_key).map(|qc| qc.class_id.as_str())
    }

    pub fn open_rows(&self) -> u64 {
        self.classes.values().map(|qc| qc.row_count as u64).sum()
    }

    pub fn memory_bytes(&self) -> usize {
        let mut bytes = std::mem::size_of::<Self>();
        bytes += self.classes.capacity()
            * (std::mem::size_of::<ClassKey>() + std::mem::size_of::<QuarantinedClass>());
        bytes += self.class_id_to_key.capacity()
            * (std::mem::size_of::<String>() + std::mem::size_of::<ClassKey>());
        for (ck, qc) in &self.classes {
            bytes += ck.capacity() * std::mem::size_of::<u32>();
            bytes += qc.class_id.capacity();
            if qc.entities.spilled() {
                bytes += qc.entities.capacity() * std::mem::size_of::<u128>();
            }
            bytes += qc.row_ids.capacity() * std::mem::size_of::<String>();
            for r in &qc.row_ids {
                bytes += r.capacity();
            }
        }
        bytes
    }
}

/// Fixed bucket histogram thresholds per spec Section 15.3 / AEG-OBS-001.
pub const HISTOGRAM_BUCKETS: [f64; 16] = [
    0.0001, 0.00025, 0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5,
    5.0, 10.0,
];

/// Engine metrics keeping AtomicU64 counters and histogram per LLR-MET-001.
pub struct EngineMetrics {
    pub rows_evaluated: AtomicU64,
    pub rows_admitted: AtomicU64,
    pub rows_quarantined: AtomicU64,
    pub rows_spooled: AtomicU64,
    pub batches_refused: AtomicU64,
    pub cross_check_failures: AtomicU64,
    pub histogram_buckets: [AtomicU64; 16],
    pub histogram_sum_micros: AtomicU64,
    pub histogram_count: AtomicU64,
}

impl Default for EngineMetrics {
    fn default() -> Self {
        Self {
            rows_evaluated: AtomicU64::new(0),
            rows_admitted: AtomicU64::new(0),
            rows_quarantined: AtomicU64::new(0),
            rows_spooled: AtomicU64::new(0),
            batches_refused: AtomicU64::new(0),
            cross_check_failures: AtomicU64::new(0),
            histogram_buckets: [
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
                AtomicU64::new(0),
            ],
            histogram_sum_micros: AtomicU64::new(0),
            histogram_count: AtomicU64::new(0),
        }
    }
}

impl EngineMetrics {
    pub fn record_batch_duration(&self, seconds: f64) {
        self.histogram_count.fetch_add(1, Ordering::Relaxed);
        let micros = (seconds * 1_000_000.0) as u64;
        self.histogram_sum_micros
            .fetch_add(micros, Ordering::Relaxed);
        for (i, &bucket) in HISTOGRAM_BUCKETS.iter().enumerate() {
            if seconds <= bucket {
                self.histogram_buckets[i].fetch_add(1, Ordering::Relaxed);
            }
        }
    }

    pub fn to_map(
        &self,
        trie_classes: u64,
        trie_memory: usize,
        is_degraded: bool,
        open_quarantine_rows: u64,
    ) -> HashMap<String, f64> {
        let mut m = HashMap::new();
        m.insert(
            "aegis_rows_evaluated_total".to_string(),
            self.rows_evaluated.load(Ordering::Relaxed) as f64,
        );
        m.insert(
            "aegis_rows_admitted_total".to_string(),
            self.rows_admitted.load(Ordering::Relaxed) as f64,
        );
        m.insert(
            "aegis_rows_quarantined_total".to_string(),
            self.rows_quarantined.load(Ordering::Relaxed) as f64,
        );
        m.insert(
            "aegis_rows_spooled_total".to_string(),
            self.rows_spooled.load(Ordering::Relaxed) as f64,
        );
        m.insert(
            "aegis_batches_refused_total".to_string(),
            self.batches_refused.load(Ordering::Relaxed) as f64,
        );
        m.insert(
            "aegis_cross_check_failures_total".to_string(),
            self.cross_check_failures.load(Ordering::Relaxed) as f64,
        );
        m.insert("aegis_trie_classes".to_string(), trie_classes as f64);
        m.insert("aegis_trie_memory_bytes".to_string(), trie_memory as f64);
        m.insert(
            "aegis_degraded_mode".to_string(),
            if is_degraded { 1.0 } else { 0.0 },
        );
        m.insert(
            "aegis_quarantine_open_rows".to_string(),
            open_quarantine_rows as f64,
        );

        let count = self.histogram_count.load(Ordering::Relaxed);
        m.insert(
            "aegis_batch_evaluation_seconds_count".to_string(),
            count as f64,
        );
        let sum_sec = (self.histogram_sum_micros.load(Ordering::Relaxed) as f64) / 1_000_000.0;
        m.insert("aegis_batch_evaluation_seconds_sum".to_string(), sum_sec);

        for (i, &bucket) in HISTOGRAM_BUCKETS.iter().enumerate() {
            let b_count = self.histogram_buckets[i].load(Ordering::Relaxed);
            m.insert(
                format!("aegis_batch_evaluation_seconds_bucket{{le=\"{bucket}\"}}"),
                b_count as f64,
            );
        }
        m.insert(
            "aegis_batch_evaluation_seconds_bucket{le=\"+Inf\"}".to_string(),
            count as f64,
        );

        m
    }
}

/// Erosion event record emitted when class count drops from >= k to 1..k-1 (AEG-DEL-003).
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct ErosionEventRecord {
    pub class_id: String,
    pub previous_count: u32,
    pub current_count: u32,
    pub watermark: String,
    pub created_at: String,
}

/// Engine internal state protected by a single RwLock (LLR-ENG-001).
pub struct EngineState {
    pub dictionaries: Vec<Dictionary>,
    pub sensitive_dict: Dictionary,
    pub trie: Trie,
    pub stage1: Option<Stage1Index>,
    pub watermark: String,
    pub sequence: u64,
    pub degraded: Option<String>,
    pub quarantine_index: QuarantineIndex,
    pub erosion_events: Vec<ErosionEventRecord>,
    pub provenance_sources: hashbrown::HashMap<ClassKey, hashbrown::HashSet<String>>,
    pub burst_history: hashbrown::HashMap<String, Vec<(f64, usize)>>,
}

/// Snapshot header JSON structure per Section 12.1.
#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct SnapshotHeader {
    pub aegis_version: String,
    pub policy_hash: String,
    pub schema_signature: String,
    pub watermark: String,
    pub sequence: u64,
    pub created_at: String,
    pub level_order: Vec<String>,
    pub subject_model: String,
    pub classes: u64,
    pub body_len: u64,
    pub body_sha256: String,
    pub body_encoding: String,
    pub encrypted: bool,
}

/// Snapshot body serialized with bincode per Section 12.1.
#[derive(Serialize, Deserialize)]
pub struct SnapshotBody {
    pub dictionaries: Vec<Dictionary>,
    pub trie: Trie,
    pub watermark: String,
    pub sequence: u64,
    pub quarantine_index: QuarantineIndex,
    #[serde(default)]
    pub erosion_events: Vec<ErosionEventRecord>,
    #[serde(default)]
    pub provenance_sources: hashbrown::HashMap<ClassKey, hashbrown::HashSet<String>>,
    #[serde(default)]
    pub burst_history: hashbrown::HashMap<String, Vec<(f64, usize)>>,
    #[serde(default)]
    pub sensitive_dict: Dictionary,
}

/// Spool header JSON structure per Section 12.2.
#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct SpoolHeader {
    pub batch_id: String,
    pub policy_hash: String,
    pub reason: String,
    pub created_at: String,
    pub rows: usize,
    pub key_id: Option<String>,
    pub nonce: String,
}

/// Core Engine struct managing admission, state transitions, build, recovery, and persistence.
pub struct EngineCore {
    pub policy: Arc<Policy>,
    pub policy_hash: String,
    pub schema_signature: String,
    pub audit_key: Option<[u8; 32]>,
    pub spool_key: Option<[u8; 32]>,
    pub spool_key_id: Option<String>,
    pub vault_key: RwLock<Option<[u8; 32]>>,
    pub vault_key_id: RwLock<String>,
    pub state: RwLock<EngineState>,
    pub metrics: Arc<EngineMetrics>,
    pub builder: RwLock<Option<Stage2Builder>>,
}

impl EngineCore {
    /// Creates a new EngineCore instance with validated policy.
    pub fn new(
        policy: Policy,
        policy_json: &str,
        audit_key: Option<[u8; 32]>,
        spool_key: Option<[u8; 32]>,
        spool_key_id: Option<String>,
    ) -> Result<Self, CoreError> {
        let policy_hash = compute_policy_hash(policy_json)?;
        let schema_signature = compute_schema_signature(&policy);

        let num_qis = policy.quasi_identifiers.len();
        let mut dictionaries = Vec::with_capacity(num_qis);
        for _ in 0..num_qis {
            dictionaries.push(Dictionary::new());
        }

        let max_memory_bytes = policy.limits.max_memory_mb * 1024 * 1024;

        let level_order: Vec<usize> = (0..num_qis).collect();
        let trie = if policy.subject_model == SubjectModel::Entity {
            Trie::new_entity(level_order, max_memory_bytes)
        } else {
            Trie::new(level_order, max_memory_bytes)
        };

        let state = EngineState {
            dictionaries,
            sensitive_dict: Dictionary::new(),
            trie,
            stage1: None,
            watermark: String::new(),
            sequence: 0,
            degraded: None,
            quarantine_index: QuarantineIndex::new(),
            erosion_events: Vec::new(),
            provenance_sources: hashbrown::HashMap::new(),
            burst_history: hashbrown::HashMap::new(),
        };

        Ok(Self {
            policy: Arc::new(policy),
            policy_hash,
            schema_signature,
            audit_key,
            spool_key,
            spool_key_id,
            vault_key: RwLock::new(None),
            vault_key_id: RwLock::new("default".to_string()),
            state: RwLock::new(state),
            metrics: Arc::new(EngineMetrics::default()),
            builder: RwLock::new(None),
        })
    }

    /// Configures the optional encrypted raw-QI vault key (`AEGIS_VAULT_KEY`) and key ID.
    pub fn set_vault_key(&self, key: Option<[u8; 32]>, key_id: Option<String>) {
        *self.vault_key.write() = key;
        if let Some(kid) = key_id {
            *self.vault_key_id.write() = kid;
        }
    }

    // -----------------------------------------------------------------
    // Build and Recovery
    // -----------------------------------------------------------------

    pub fn build_begin(&self, watermark: &str) {
        let max_memory_bytes = self.policy.limits.max_memory_mb * 1024 * 1024;
        let b = Stage2Builder::new(
            (*self.policy).clone(),
            watermark.to_string(),
            max_memory_bytes,
        );
        *self.builder.write() = Some(b);
    }

    pub fn build_feed(&self, batch: &RecordBatch) -> Result<(), CoreError> {
        let mut guard = self.builder.write();
        let b = guard
            .as_mut()
            .ok_or_else(|| CoreError::InvalidValue("build_begin was not called".to_string()))?;
        b.feed_batch(batch)
    }

    pub fn build_finish(&self) -> Result<BaselineReport, CoreError> {
        let builder = self
            .builder
            .write()
            .take()
            .ok_or_else(|| CoreError::InvalidValue("build_begin was not called".to_string()))?;
        let (trie, dictionaries, sensitive_dict, report) = builder.finish_with_sensitive()?;

        let mut st = self.state.write();
        st.trie = trie;
        st.dictionaries = dictionaries;
        st.sensitive_dict = sensitive_dict;
        st.watermark = report.watermark.clone();
        st.sequence = 0;

        Ok(report)
    }

    pub fn compute_class_id_for_key(&self, st: &EngineState, ck: &ClassKey) -> String {
        let sig_bytes = from_hex_32(&self.schema_signature).unwrap_or([0u8; 32]);
        let audit_key_bytes = self.audit_key.unwrap_or([0u8; 32]);
        let mut evaluated_vals = Vec::with_capacity(ck.len());
        for (dim, &code) in ck.iter().enumerate() {
            evaluated_vals.push(
                st.dictionaries[dim]
                    .get_value(code)
                    .cloned()
                    .unwrap_or(crate::value::Value::Null),
            );
        }
        let canonical_bytes = encode_canonical_class_bytes(&sig_bytes, &evaluated_vals);
        compute_class_id(&audit_key_bytes, &canonical_bytes)
    }

    pub fn apply_changes(
        &self,
        watermark: &str,
        inserted: Option<&RecordBatch>,
        deleted: Option<&RecordBatch>,
    ) -> Result<Vec<ErosionEventRecord>, CoreError> {
        let mut st = self.state.write();
        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let num_qis = self.policy.quasi_identifiers.len();

        if let Some(batch) = inserted {
            if batch.num_rows() > 0 {
                let num_rows = batch.num_rows();
                let mut row_keys = Vec::with_capacity(num_rows);
                for r in 0..num_rows {
                    let mut ck = ClassKey::with_capacity(num_qis);
                    for (dim, qi) in self.policy.quasi_identifiers.iter().enumerate() {
                        let col_idx = batch.schema().index_of(&qi.column).map_err(|_| {
                            CoreError::schema_mismatch(&qi.column, "missing column in change batch")
                        })?;
                        let raw_vals = crate::ingest::ingest_array_column(
                            batch.column(col_idx),
                            qi.qi_type,
                            &qi.column,
                        )?;
                        let val = raw_vals[r].as_ref().map_err(|e| e.clone())?;
                        let norm = crate::normalize::normalize_value(val, qi.normalize.as_ref())?;
                        let gen =
                            crate::generalize::generalize_value(&norm, qi.generalize.as_ref())?;
                        let code = st.dictionaries[dim].get_or_insert(&gen);
                        ck.push(code);
                    }
                    row_keys.push(ck);
                }

                // Ingest into trie
                if is_entity {
                    let ek_name = self.policy.entity_key.as_ref().unwrap();
                    let ek_idx = batch.schema().index_of(ek_name).map_err(|_| {
                        CoreError::schema_mismatch(ek_name, "missing entity key column")
                    })?;
                    let col = batch.column(ek_idx);
                    for (r, ck) in row_keys.into_iter().enumerate() {
                        if let Some(ent_id) = crate::entity::extract_entity_token(col, r) {
                            st.trie.insert_entity_encounter(&ck, ent_id, 1)?;
                        }
                    }
                } else {
                    for ck in row_keys {
                        st.trie.insert_or_add(&ck, 1)?;
                    }
                }
            }
        }

        let mut erosion_records = Vec::new();
        if let Some(batch) = deleted {
            if batch.num_rows() > 0 {
                let num_rows = batch.num_rows();
                let mut row_keys = Vec::with_capacity(num_rows);
                for r in 0..num_rows {
                    let mut ck = ClassKey::with_capacity(num_qis);
                    for (dim, qi) in self.policy.quasi_identifiers.iter().enumerate() {
                        let col_idx = batch.schema().index_of(&qi.column).map_err(|_| {
                            CoreError::schema_mismatch(&qi.column, "missing column in delete batch")
                        })?;
                        let raw_vals = crate::ingest::ingest_array_column(
                            batch.column(col_idx),
                            qi.qi_type,
                            &qi.column,
                        )?;
                        let val = raw_vals[r].as_ref().map_err(|e| e.clone())?;
                        let norm = crate::normalize::normalize_value(val, qi.normalize.as_ref())?;
                        let gen =
                            crate::generalize::generalize_value(&norm, qi.generalize.as_ref())?;
                        let code = st.dictionaries[dim].get_or_insert(&gen);
                        ck.push(code);
                    }
                    row_keys.push(ck);
                }

                if is_entity {
                    let ek_name = self.policy.entity_key.as_ref().unwrap();
                    let ek_idx = batch.schema().index_of(ek_name).map_err(|_| {
                        CoreError::schema_mismatch(ek_name, "missing entity key column")
                    })?;
                    let col = batch.column(ek_idx);
                    for (r, ck) in row_keys.into_iter().enumerate() {
                        if let Some(ent_id) = crate::entity::extract_entity_token(col, r) {
                            let prev = st.trie.lookup(&ck);
                            let new_count = st.trie.subtract_entity_encounter(&ck, ent_id, 1);
                            if prev >= self.policy.k && new_count > 0 && new_count < self.policy.k {
                                let class_id = self.compute_class_id_for_key(&st, &ck);
                                let rec = ErosionEventRecord {
                                    class_id,
                                    previous_count: prev,
                                    current_count: new_count,
                                    watermark: watermark.to_string(),
                                    created_at: Utc::now().to_rfc3339(),
                                };
                                st.erosion_events.push(rec.clone());
                                erosion_records.push(rec);
                            }
                        }
                    }
                } else {
                    for ck in row_keys {
                        let prev = st.trie.lookup(&ck);
                        let new_count = st.trie.subtract(&ck, 1);
                        if prev >= self.policy.k && new_count > 0 && new_count < self.policy.k {
                            let class_id = self.compute_class_id_for_key(&st, &ck);
                            let rec = ErosionEventRecord {
                                class_id,
                                previous_count: prev,
                                current_count: new_count,
                                watermark: watermark.to_string(),
                                created_at: Utc::now().to_rfc3339(),
                            };
                            st.erosion_events.push(rec.clone());
                            erosion_records.push(rec);
                        }
                    }
                }
            }
        }

        st.watermark = watermark.to_string();
        st.sequence += 1;
        Ok(erosion_records)
    }

    pub fn retract(
        &self,
        batch: &RecordBatch,
        watermark: &str,
    ) -> Result<Vec<ErosionEventRecord>, CoreError> {
        self.apply_changes(watermark, None, Some(batch))
    }

    pub fn undo_retract(&self, batch: &RecordBatch) -> Result<(), CoreError> {
        let wm = self.state.read().watermark.clone();
        self.apply_changes(&wm, Some(batch), None)?;
        Ok(())
    }

    pub fn open_erosion_events(&self) -> Vec<ErosionEventRecord> {
        self.state.read().erosion_events.clone()
    }

    pub fn clear_erosion_events(&self) {
        self.state.write().erosion_events.clear();
    }

    // -----------------------------------------------------------------
    // Snapshot Management (Section 12.1 / LLR-SNP-001..003)
    // -----------------------------------------------------------------

    pub fn write_snapshot(&self, path: &Path) -> Result<SnapshotHeader, CoreError> {
        let (body_bytes, header) = {
            let st = self.state.read();
            let body = SnapshotBody {
                dictionaries: st.dictionaries.clone(),
                trie: st.trie.clone(),
                watermark: st.watermark.clone(),
                sequence: st.sequence,
                quarantine_index: st.quarantine_index.clone(),
                erosion_events: st.erosion_events.clone(),
                provenance_sources: st.provenance_sources.clone(),
                burst_history: st.burst_history.clone(),
                sensitive_dict: st.sensitive_dict.clone(),
            };
            let body_bytes = bincode::serialize(&body)
                .map_err(|e| CoreError::InvalidValue(format!("Failed to serialize body: {e}")))?;

            let mut hasher = Sha256::new();
            hasher.update(&body_bytes);
            let sha256_hex = to_hex(&hasher.finalize());

            let level_order_cols: Vec<String> = st
                .trie
                .level_order()
                .iter()
                .map(|&i| self.policy.quasi_identifiers[i].column.clone())
                .collect();

            let header = SnapshotHeader {
                aegis_version: env!("CARGO_PKG_VERSION").to_string(),
                policy_hash: self.policy_hash.clone(),
                schema_signature: self.schema_signature.clone(),
                watermark: st.watermark.clone(),
                sequence: st.sequence,
                created_at: Utc::now().to_rfc3339(),
                level_order: level_order_cols,
                subject_model: match self.policy.subject_model {
                    SubjectModel::Entity => "ENTITY".to_string(),
                    SubjectModel::Event => "EVENT".to_string(),
                },
                classes: st.trie.classes(),
                body_len: body_bytes.len() as u64,
                body_sha256: sha256_hex,
                body_encoding: "bincode-serde-1".to_string(),
                encrypted: false,
            };

            (body_bytes, header)
        };

        let header_json = serde_json::to_string(&header)
            .map_err(|e| CoreError::InvalidValue(format!("Failed to serialize header: {e}")))?;
        let header_bytes = header_json.as_bytes();
        let header_len = header_bytes.len() as u32;

        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let tmp_path = path.with_extension("tmp");

        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            let mut file = fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .mode(0o600)
                .open(&tmp_path)?;
            file.write_all(SNAPSHOT_MAGIC)?;
            file.write_all(&SNAPSHOT_FORMAT_VERSION.to_le_bytes())?;
            file.write_all(&header_len.to_le_bytes())?;
            file.write_all(header_bytes)?;
            file.write_all(&body_bytes)?;
            file.flush()?;
            file.sync_all()?;
        }
        #[cfg(not(unix))]
        {
            let mut file = fs::File::create(&tmp_path)?;
            file.write_all(SNAPSHOT_MAGIC)?;
            file.write_all(&SNAPSHOT_FORMAT_VERSION.to_le_bytes())?;
            file.write_all(&header_len.to_le_bytes())?;
            file.write_all(header_bytes)?;
            file.write_all(&body_bytes)?;
            file.flush()?;
            file.sync_all()?;
        }

        fs::rename(&tmp_path, path)?;
        if let Some(parent) = path.parent() {
            if let Ok(dir) = fs::File::open(parent) {
                let _ = dir.sync_all();
            }
        }

        Ok(header)
    }

    pub fn read_snapshot_header(path: &Path) -> Result<SnapshotHeader, CoreError> {
        let file_bytes = fs::read(path)?;
        if file_bytes.len() < 14 {
            return Err(CoreError::SnapshotFormat(
                "Snapshot file too small to contain valid header".to_string(),
            ));
        }
        if &file_bytes[0..8] != SNAPSHOT_MAGIC {
            return Err(CoreError::SnapshotFormat(
                "Snapshot magic bytes mismatch".to_string(),
            ));
        }
        let format_ver = u16::from_le_bytes([file_bytes[8], file_bytes[9]]);
        if format_ver != SNAPSHOT_FORMAT_VERSION {
            return Err(CoreError::SnapshotFormat(format!(
                "Unsupported snapshot version {format_ver}"
            )));
        }
        let header_len = u32::from_le_bytes([
            file_bytes[10],
            file_bytes[11],
            file_bytes[12],
            file_bytes[13],
        ]) as usize;
        if file_bytes.len() < 14 + header_len {
            return Err(CoreError::SnapshotFormat(
                "Truncated snapshot header".to_string(),
            ));
        }
        let header: SnapshotHeader = serde_json::from_slice(&file_bytes[14..14 + header_len])
            .map_err(|e| CoreError::SnapshotFormat(format!("Failed to parse header JSON: {e}")))?;
        Ok(header)
    }

    pub fn load_snapshot(&self, path: &Path) -> Result<SnapshotHeader, CoreError> {
        let file_bytes = fs::read(path)?;
        if file_bytes.len() < 14 {
            return Err(CoreError::SnapshotFormat(
                "Snapshot file too small".to_string(),
            ));
        }
        if &file_bytes[0..8] != SNAPSHOT_MAGIC {
            return Err(CoreError::SnapshotFormat(
                "Snapshot magic mismatch".to_string(),
            ));
        }
        let format_ver = u16::from_le_bytes([file_bytes[8], file_bytes[9]]);
        if format_ver != SNAPSHOT_FORMAT_VERSION {
            return Err(CoreError::SnapshotFormat(format!(
                "Unsupported format version {format_ver}"
            )));
        }
        let header_len = u32::from_le_bytes([
            file_bytes[10],
            file_bytes[11],
            file_bytes[12],
            file_bytes[13],
        ]) as usize;
        if file_bytes.len() < 14 + header_len {
            return Err(CoreError::SnapshotFormat("Truncated header".to_string()));
        }

        let header: SnapshotHeader = serde_json::from_slice(&file_bytes[14..14 + header_len])
            .map_err(|e| CoreError::SnapshotFormat(format!("Invalid header JSON: {e}")))?;

        if header.schema_signature != self.schema_signature {
            return Err(CoreError::SnapshotPolicyMismatch(format!(
                "Expected schema signature '{}', got '{}'",
                self.schema_signature, header.schema_signature
            )));
        }

        let body_start = 14 + header_len;
        let body_bytes = &file_bytes[body_start..];
        if body_bytes.len() != header.body_len as usize {
            return Err(CoreError::SnapshotCorrupt(format!(
                "Body length mismatch: expected {}, got {}",
                header.body_len,
                body_bytes.len()
            )));
        }

        let mut hasher = Sha256::new();
        hasher.update(body_bytes);
        let actual_sha = to_hex(&hasher.finalize());
        if actual_sha != header.body_sha256 {
            return Err(CoreError::SnapshotCorrupt(format!(
                "SHA-256 mismatch: expected {}, got {}",
                header.body_sha256, actual_sha
            )));
        }

        let body: SnapshotBody = bincode::deserialize(body_bytes)
            .map_err(|e| CoreError::SnapshotCorrupt(format!("Bincode decode failed: {e}")))?;

        let mut st = self.state.write();
        st.dictionaries = body.dictionaries;
        st.trie = body.trie;
        st.watermark = body.watermark;
        st.sequence = body.sequence;
        st.quarantine_index = body.quarantine_index;
        st.erosion_events = body.erosion_events;
        st.provenance_sources = body.provenance_sources;
        st.burst_history = body.burst_history;
        st.sensitive_dict = body.sensitive_dict;

        Ok(header)
    }

    // -----------------------------------------------------------------
    // Spool Management (Section 12.2 / LLR-SPL-001..005)
    // -----------------------------------------------------------------

    pub fn spool_write(
        &self,
        directory: &Path,
        batch: &RecordBatch,
        batch_id: &str,
        reason: &str,
    ) -> Result<String, CoreError> {
        let spool_key = self.spool_key.ok_or_else(|| CoreError::KeyMissing {
            name: "AEGIS_SPOOL_KEY".to_string(),
        })?;

        // Format filename: <20-digit zero-padded sequence>-<batch_id>.aegisspool
        let seq = self.sequence();
        let safe_id: String = batch_id
            .chars()
            .map(|c| {
                if c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-' {
                    c
                } else {
                    '_'
                }
            })
            .collect();
        let table_name = &self.policy.table.name;
        let dir = directory.join(table_name);
        fs::create_dir_all(&dir)?;

        let filename = format!("{seq:020}-{safe_id}.aegisspool");
        let path = dir.join(filename);
        let tmp_path = path.with_extension("tmp");

        // Serialize Arrow batch to IPC stream
        let mut ipc_bytes = Vec::new();
        {
            let mut writer =
                arrow_ipc::writer::StreamWriter::try_new(&mut ipc_bytes, &batch.schema())
                    .map_err(|e| CoreError::InvalidValue(format!("IPC writer failed: {e}")))?;
            writer
                .write(batch)
                .map_err(|e| CoreError::InvalidValue(format!("IPC write failed: {e}")))?;
            writer
                .finish()
                .map_err(|e| CoreError::InvalidValue(format!("IPC finish failed: {e}")))?;
        }

        // Generate 12 random nonce bytes
        let mut nonce_bytes = [0u8; 12];
        rand::thread_rng().fill_bytes(&mut nonce_bytes);
        let nonce_b64 =
            base64::Engine::encode(&base64::engine::general_purpose::STANDARD, nonce_bytes);

        let header = SpoolHeader {
            batch_id: batch_id.to_string(),
            policy_hash: self.policy_hash.clone(),
            reason: reason.to_string(),
            created_at: Utc::now().to_rfc3339(),
            rows: batch.num_rows(),
            key_id: self.spool_key_id.clone(),
            nonce: nonce_b64,
        };
        let header_json = serde_json::to_string(&header).map_err(|e| {
            CoreError::InvalidValue(format!("Header JSON serialization failed: {e}"))
        })?;
        let header_bytes = header_json.as_bytes();
        let header_len = header_bytes.len() as u32;

        let mut aad = Vec::with_capacity(14 + header_bytes.len());
        aad.extend_from_slice(SPOOL_MAGIC);
        aad.extend_from_slice(&SPOOL_FORMAT_VERSION.to_le_bytes());
        aad.extend_from_slice(&header_len.to_le_bytes());
        aad.extend_from_slice(header_bytes);

        // Encrypt with AES-256-GCM
        let cipher = Aes256Gcm::new_from_slice(&spool_key)
            .map_err(|e| CoreError::SpoolCrypto(format!("Key initialization failed: {e}")))?;
        let nonce = Nonce::from_slice(&nonce_bytes);
        let ciphertext = cipher
            .encrypt(
                nonce,
                Payload {
                    msg: &ipc_bytes,
                    aad: &aad,
                },
            )
            .map_err(|e| CoreError::SpoolCrypto(format!("Encryption failed: {e}")))?;

        // Check spool capacity limit per LLR-SPL-003 and AEG-FLT-005:
        // Track total spool bytes; when adding a file would exceed limits.spool_max_mb,
        // raise SpoolFullError and write nothing.
        let max_bytes = (self.policy.limits.spool_max_mb as u64) * 1024 * 1024;
        let current_bytes = self.spool_bytes(directory);
        let new_file_bytes = (aad.len() + ciphertext.len()) as u64;
        if current_bytes + new_file_bytes > max_bytes {
            return Err(CoreError::SpoolFull(format!(
                "Spool capacity exceeded: current {current_bytes} bytes + new {new_file_bytes} bytes > max {max_bytes} bytes (spool_max_mb = {})",
                self.policy.limits.spool_max_mb
            )));
        }

        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            let mut file = fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .mode(0o600)
                .open(&tmp_path)?;
            file.write_all(&aad)?;
            file.write_all(&ciphertext)?;
            file.flush()?;
            file.sync_all()?;
        }
        #[cfg(not(unix))]
        {
            let mut file = fs::File::create(&tmp_path)?;
            file.write_all(&aad)?;
            file.write_all(&ciphertext)?;
            file.flush()?;
            file.sync_all()?;
        }

        fs::rename(&tmp_path, &path)?;
        if let Ok(dir_file) = fs::File::open(&dir) {
            let _ = dir_file.sync_all();
        }

        self.metrics
            .rows_spooled
            .fetch_add(batch.num_rows() as u64, Ordering::Relaxed);

        Ok(path.to_string_lossy().to_string())
    }

    pub fn spool_read(
        &self,
        path: &Path,
    ) -> Result<(HashMap<String, serde_json::Value>, RecordBatch), CoreError> {
        let spool_key = self.spool_key.ok_or_else(|| CoreError::KeyMissing {
            name: "AEGIS_SPOOL_KEY".to_string(),
        })?;

        let file_bytes = fs::read(path)?;
        if file_bytes.len() < 14 {
            return Err(CoreError::SpoolCrypto("Spool file too small".to_string()));
        }
        if &file_bytes[0..8] != SPOOL_MAGIC {
            return Err(CoreError::SpoolCrypto("Spool magic mismatch".to_string()));
        }
        let format_ver = u16::from_le_bytes([file_bytes[8], file_bytes[9]]);
        if format_ver != SPOOL_FORMAT_VERSION {
            return Err(CoreError::SpoolCrypto(format!(
                "Unsupported spool format version {format_ver}"
            )));
        }
        let header_len = u32::from_le_bytes([
            file_bytes[10],
            file_bytes[11],
            file_bytes[12],
            file_bytes[13],
        ]) as usize;
        if file_bytes.len() < 14 + header_len {
            return Err(CoreError::SpoolCrypto("Truncated spool header".to_string()));
        }

        let header_bytes = &file_bytes[14..14 + header_len];
        let header: SpoolHeader = serde_json::from_slice(header_bytes)
            .map_err(|e| CoreError::SpoolCrypto(format!("Invalid spool header JSON: {e}")))?;

        let aad = &file_bytes[0..14 + header_len];
        let ciphertext = &file_bytes[14 + header_len..];

        let nonce_bytes =
            base64::Engine::decode(&base64::engine::general_purpose::STANDARD, &header.nonce)
                .map_err(|e| CoreError::SpoolCrypto(format!("Invalid base64 nonce: {e}")))?;
        if nonce_bytes.len() != 12 {
            return Err(CoreError::SpoolCrypto(
                "Nonce must be exactly 12 bytes".to_string(),
            ));
        }

        let cipher = Aes256Gcm::new_from_slice(&spool_key)
            .map_err(|e| CoreError::SpoolCrypto(format!("Key init error: {e}")))?;
        let nonce = Nonce::from_slice(&nonce_bytes);
        let plaintext = cipher
            .decrypt(
                nonce,
                Payload {
                    msg: ciphertext,
                    aad,
                },
            )
            .map_err(|e| CoreError::SpoolCrypto(format!("Decryption failed: {e}")))?;

        let cursor = std::io::Cursor::new(plaintext);
        let mut reader = arrow_ipc::reader::StreamReader::try_new(cursor, None)
            .map_err(|e| CoreError::SpoolCrypto(format!("IPC reader init failed: {e}")))?;
        let batch = reader
            .next()
            .ok_or_else(|| CoreError::SpoolCrypto("Empty IPC stream in spool file".to_string()))?
            .map_err(|e| CoreError::SpoolCrypto(format!("IPC record batch read failed: {e}")))?;

        let header_map: HashMap<String, serde_json::Value> =
            serde_json::from_slice(header_bytes).unwrap_or_default();

        Ok((header_map, batch))
    }

    /// Calculate total bytes of all emergency spool files for this table in directory.
    pub fn spool_bytes(&self, directory: &Path) -> u64 {
        let dir = directory.join(&self.policy.table.name);
        let mut current_bytes = 0u64;
        if let Ok(entries) = fs::read_dir(&dir) {
            for entry in entries.flatten() {
                if let Ok(meta) = entry.metadata() {
                    if meta.is_file() {
                        if let Some(ext) = entry.path().extension() {
                            if ext == "aegisspool" {
                                current_bytes += meta.len();
                            }
                        }
                    }
                }
            }
        }
        current_bytes
    }

    // -----------------------------------------------------------------
    // Stage 1 Management
    // -----------------------------------------------------------------

    pub fn set_stage1_bounds(
        &self,
        watermark: &str,
        bounds_batch: &RecordBatch,
        coverage_ok: bool,
    ) -> Result<(), CoreError> {
        let mut st = self.state.write();
        let wm = crate::trie::Watermark::new(st.sequence, watermark);
        let s1 = Stage1Index::from_record_batch(&self.policy, bounds_batch, wm, coverage_ok)?;
        st.stage1 = Some(s1);
        Ok(())
    }

    pub fn corrupt_trie_for_tests(&self, batch: &RecordBatch, delta: u32) -> Result<(), CoreError> {
        let ingested = crate::ingest::ingest_record_batch(batch, &self.policy)?;
        let num_qis = self.policy.quasi_identifiers.len();
        let mut st = self.state.write();

        for raw_vals in ingested.rows.into_iter().flatten() {
            let mut key = SmallVec::with_capacity(num_qis);
            for (dim, qi) in self.policy.quasi_identifiers.iter().enumerate() {
                let proc_val = crate::build::process_qi_value(&raw_vals[dim], qi)?;
                let code = st.dictionaries[dim].get_or_insert(&proc_val);
                key.push(code);
            }
            st.trie.insert_or_add(&key, delta)?;
        }
        Ok(())
    }

    pub fn query_class_counts(&self, batch: &RecordBatch) -> Result<Vec<(String, u32)>, CoreError> {
        let ingested = crate::ingest::ingest_record_batch(batch, &self.policy)?;
        let num_qis = self.policy.quasi_identifiers.len();
        let st = self.state.read();
        let mut results = Vec::with_capacity(ingested.num_rows);

        for row_res in ingested.rows {
            match row_res {
                Ok(raw_vals) => {
                    let mut key = SmallVec::with_capacity(num_qis);
                    let mut all_found = true;
                    for (dim, qi) in self.policy.quasi_identifiers.iter().enumerate() {
                        let proc_val = crate::build::process_qi_value(&raw_vals[dim], qi)?;
                        if let Some(code) = st.dictionaries[dim].get_code(&proc_val) {
                            key.push(code);
                        } else {
                            all_found = false;
                            break;
                        }
                    }
                    if all_found {
                        let class_id = self.compute_class_id_for_key(&st, &key);
                        let count = st.trie.lookup(&key);
                        results.push((class_id, count));
                    } else {
                        results.push((String::new(), 0));
                    }
                }
                Err(_) => {
                    results.push((String::new(), 0));
                }
            }
        }
        Ok(results)
    }

    pub fn trie_classes(&self) -> u64 {
        self.state.read().trie.classes()
    }

    pub fn export_class_counts(&self) -> Vec<(String, u32)> {
        let st = self.state.read();
        let classes = st.trie.iter_classes();
        let mut results = Vec::with_capacity(classes.len());
        for (ck, count) in classes {
            let class_id = self.compute_class_id_for_key(&st, &ck);
            results.push((class_id, count));
        }
        results
    }

    /// Exports active Stage 2 classes with decoded QI values, counts, and Shannon effective-l
    /// for zero-I/O in-memory policy coarsening projection (`steward-runner`).
    pub fn export_trie_snapshot_classes(&self) -> Vec<(String, Vec<Value>, u32, f64)> {
        let st = self.state.read();
        let classes = st.trie.iter_classes();
        let mut results = Vec::with_capacity(classes.len());
        for (ck, count) in classes {
            let class_id = self.compute_class_id_for_key(&st, &ck);
            let mut vals = Vec::with_capacity(ck.len());
            for (dim, &code) in ck.iter().enumerate() {
                vals.push(
                    st.dictionaries[dim]
                        .get_value(code)
                        .cloned()
                        .unwrap_or(Value::Null),
                );
            }
            let eff_l = st.trie.effective_l_with_candidates(&ck, &[]);
            results.push((class_id, vals, count, eff_l));
        }
        results
    }

    /// Decrypts `_aegis_raw_vault` envelopes on a quarantined RecordBatch and replaces the
    /// QI columns with the restored raw normalized values for boundary-shift re-evaluation.
    pub fn decrypt_quarantine_vault(
        &self,
        batch: &RecordBatch,
        keyring: &BTreeMap<String, [u8; 32]>,
        revoked_windows: &HashSet<u64>,
    ) -> Result<RecordBatch, CoreError> {
        let num_rows = batch.num_rows();
        if num_rows == 0 {
            return Ok(batch.clone());
        }
        let vault_idx = batch.schema().index_of("_aegis_raw_vault").map_err(|_| {
            CoreError::schema_mismatch("_aegis_raw_vault", "missing raw vault column")
        })?;
        let rid_idx = batch
            .schema()
            .index_of("_aegis_row_id")
            .map_err(|_| CoreError::schema_mismatch("_aegis_row_id", "missing row id column"))?;
        let vault_col = batch.column(vault_idx).as_string::<i32>();
        let rid_col = batch.column(rid_idx).as_string::<i32>();

        let num_qis = self.policy.quasi_identifiers.len();
        let mut decrypted_per_qi: Vec<Vec<Value>> = vec![Vec::with_capacity(num_rows); num_qis];
        let mut row_decrypted: Vec<bool> = vec![false; num_rows];

        for (r, is_dec) in row_decrypted.iter_mut().enumerate().take(num_rows) {
            if vault_col.is_null(r) {
                for qi_vec in &mut decrypted_per_qi {
                    qi_vec.push(Value::Null);
                }
                continue;
            }
            let enc = vault_col.value(r);
            let rid = rid_col.value(r);
            let vals = decrypt_vault_entry(
                enc,
                keyring,
                revoked_windows,
                &self.policy.table.name,
                rid,
                &self.schema_signature,
            )?;
            if vals.len() != num_qis {
                return Err(CoreError::SpoolCrypto(format!(
                    "Vault tuple arity {} does not match policy QI count {num_qis}",
                    vals.len()
                )));
            }
            *is_dec = true;
            for (qi_idx, v) in vals.into_iter().enumerate() {
                decrypted_per_qi[qi_idx].push(v);
            }
        }

        // Rebuild RecordBatch replacing QI columns for rows that had vault payloads
        let qi_col_to_idx: HashMap<&str, usize> = self
            .policy
            .quasi_identifiers
            .iter()
            .enumerate()
            .map(|(i, q)| (q.column.as_str(), i))
            .collect();

        let mut fields = Vec::with_capacity(batch.num_columns());
        let mut columns: Vec<ArrayRef> = Vec::with_capacity(batch.num_columns());
        for (idx, field) in batch.schema().fields().iter().enumerate() {
            if let Some(&qi_idx) = qi_col_to_idx.get(field.name().as_str()) {
                let qi = &self.policy.quasi_identifiers[qi_idx];
                let existing = ingest_array_column(batch.column(idx), qi.qi_type, &qi.column)?;
                let mut merged_vals = Vec::with_capacity(num_rows);
                for (r, &is_dec) in row_decrypted.iter().enumerate() {
                    if is_dec {
                        merged_vals.push(decrypted_per_qi[qi_idx][r].clone());
                    } else {
                        merged_vals.push(existing[r].clone().unwrap_or(Value::Null));
                    }
                }
                columns.push(values_to_arrow_array(&merged_vals, field.data_type())?);
                fields.push(field.clone());
            } else {
                fields.push(field.clone());
                columns.push(Arc::clone(batch.column(idx)));
            }
        }

        let schema = Arc::new(Schema::new(fields));
        RecordBatch::try_new(schema, columns)
            .map_err(|e| CoreError::Internal(format!("Failed to build decrypted batch: {e}")))
    }

    pub fn stage1_status(&self) -> HashMap<String, serde_json::Value> {
        let st = self.state.read();
        let mut m = HashMap::new();
        match &st.stage1 {
            Some(s1) => {
                m.insert("enabled".to_string(), serde_json::Value::Bool(true));
                m.insert(
                    "fresh".to_string(),
                    serde_json::Value::Bool(s1.is_fresh(st.sequence)),
                );
                m.insert(
                    "sequence".to_string(),
                    serde_json::Value::Number(st.sequence.into()),
                );
                m.insert(
                    "units_count".to_string(),
                    serde_json::Value::Number(s1.raw_units.len().into()),
                );
                m.insert(
                    "cliques_count".to_string(),
                    serde_json::Value::Number(s1.cliques.len().into()),
                );
            }
            None => {
                m.insert("enabled".to_string(), serde_json::Value::Bool(false));
            }
        }
        m
    }

    pub fn morton_sort_indices(&self, batch: &RecordBatch) -> Result<Vec<usize>, CoreError> {
        let num_rows = batch.num_rows();
        if num_rows <= 1 {
            return Ok((0..num_rows).collect());
        }

        // Use up to 3 quasi-identifier columns for Morton encoding
        let num_dims = self.policy.quasi_identifiers.len().min(3);
        let mut dim_arrays = Vec::with_capacity(num_dims);
        for qi in self.policy.quasi_identifiers.iter().take(num_dims) {
            let col_idx = batch.schema().index_of(&qi.column).map_err(|_| {
                CoreError::schema_mismatch(&qi.column, "missing column for morton sort")
            })?;
            dim_arrays.push(batch.column(col_idx));
        }

        let mut row_morton: Vec<(u64, usize)> = Vec::with_capacity(num_rows);
        for r in 0..num_rows {
            let mut coords: [u16; 3] = [0; 3];
            for (d, arr) in dim_arrays.iter().enumerate() {
                if !arr.is_null(r) {
                    if let Some(int_arr) = arr.as_primitive_opt::<arrow_array::types::Int64Type>() {
                        coords[d] = (int_arr.value(r) & 0xFFFF) as u16;
                    } else if let Some(int_arr) =
                        arr.as_primitive_opt::<arrow_array::types::Int32Type>()
                    {
                        coords[d] = (int_arr.value(r) & 0xFFFF) as u16;
                    } else if let Some(str_arr) = arr.as_string_opt::<i32>() {
                        let h = xxhash_rust::xxh3::xxh3_64(str_arr.value(r).as_bytes());
                        coords[d] = (h & 0xFFFF) as u16;
                    }
                }
            }
            let morton_code = morton_encode(&coords[0..num_dims]);
            row_morton.push((morton_code, r));
        }

        row_morton.sort_by_key(|&(code, r)| (code, r));
        Ok(row_morton.into_iter().map(|(_, r)| r).collect())
    }

    // -----------------------------------------------------------------
    // Evaluation & Apply (Section 4.5 / 9.1 / 9.2)
    // -----------------------------------------------------------------

    pub fn evaluate(
        &self,
        batch: &RecordBatch,
        batch_id: &str,
        opts: &EvalOptions,
    ) -> Result<EvaluationPlan, CoreError> {
        let (plan, elapsed) = {
            let st = self.state.read();
            let vkey_guard = self.vault_key.read();
            let vkid_guard = self.vault_key_id.read();
            let vault_ctx = if self.policy.quarantine.encrypted_raw_vault {
                vkey_guard.as_ref().map(|k| VaultContext {
                    master_key: k,
                    key_id: vkid_guard.as_str(),
                    window_hours: self.policy.quarantine.vault_window_hours,
                    table_name: &self.policy.table.name,
                    schema_sig_hex: &self.schema_signature,
                })
            } else {
                None
            };

            let start = std::time::Instant::now();
            let evaluator = GateEvaluator::new(
                &self.policy,
                &self.policy_hash,
                &st.dictionaries,
                &st.trie,
                st.stage1.as_ref(),
                st.sequence,
                &st.watermark,
                st.degraded.is_some(),
                self.audit_key.as_ref().map(|k| k.as_slice()),
            )
            .with_provenance_sources(Some(&st.provenance_sources))
            .with_burst_history(Some(&st.burst_history))
            .with_vault_ctx(vault_ctx)
            .with_sensitive_dict(Some(&st.sensitive_dict));

            let res = evaluator.evaluate(batch, batch_id, opts);
            (res, start.elapsed().as_secs_f64())
        };

        match plan {
            Ok(p) => {
                self.metrics
                    .rows_evaluated
                    .fetch_add(batch.num_rows() as u64, Ordering::Relaxed);
                self.metrics
                    .rows_admitted
                    .fetch_add(p.counts.admitted as u64, Ordering::Relaxed);
                self.metrics
                    .rows_quarantined
                    .fetch_add(p.counts.quarantined as u64, Ordering::Relaxed);
                self.metrics
                    .rows_spooled
                    .fetch_add(p.counts.spooled as u64, Ordering::Relaxed);
                self.metrics.record_batch_duration(elapsed);
                Ok(p)
            }
            Err(e) => {
                self.metrics.batches_refused.fetch_add(1, Ordering::Relaxed);
                Err(e)
            }
        }
    }

    pub fn validate_plan(&self, plan: &EvaluationPlan) -> Result<(), CoreError> {
        if plan.policy_hash != self.policy_hash {
            return Err(CoreError::PolicyInvalid(vec![format!(
                "Plan policy hash '{}' does not match engine policy hash '{}'",
                plan.policy_hash, self.policy_hash
            )]));
        }
        Ok(())
    }

    pub fn apply(
        &self,
        plan: &EvaluationPlan,
        new_watermark: &str,
    ) -> Result<Vec<String>, CoreError> {
        let mut st = self.state.write();

        // If in degraded mode per LLR-ENG-004: trie and entity updates are skipped
        if st.degraded.is_some() {
            st.sequence += 1;
            st.watermark = new_watermark.to_string();
            return Ok(Vec::new());
        }

        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let mut candidate_class_ids = Vec::new();

        // 1. Insert novel values into dictionaries and map provisional codes
        for delta in &plan.deltas {
            let mut perm_class_key = delta.class_key.clone();
            for nv in &delta.novel_values {
                let perm_code = st.dictionaries[nv.dimension].get_or_insert(&nv.value);
                if perm_class_key[nv.dimension] == nv.provisional_code {
                    perm_class_key[nv.dimension] = perm_code;
                }
            }

            // 2. Update trie & entity bookkeeper
            if is_entity {
                let encounters: Vec<(u128, u32)> = delta.entity_counts.to_vec();
                st.trie
                    .insert_entity_encounters(&perm_class_key, &encounters)?;
            } else if delta.row_count > 0 {
                st.trie.insert_or_add(&perm_class_key, delta.row_count)?;
            }

            // 2b. Record sensitive-attribute frequencies for l-diversity sketches
            for (sval, scnt) in &delta.sensitive_counts {
                let scode = st.sensitive_dict.get_or_insert(sval);
                st.trie
                    .record_sensitive_count(&perm_class_key, scode, *scnt);
            }

            // 3. Check if touched class has quarantined rows
            if let Some(cid) = st.quarantine_index.get_class_id(&perm_class_key) {
                if !candidate_class_ids.iter().any(|c| c == cid) {
                    candidate_class_ids.push(cid.to_string());
                }
            }

            // 3b. Update provenance sources with permanent class key
            if !delta.sources.is_empty() {
                let entry = st
                    .provenance_sources
                    .entry(perm_class_key.clone())
                    .or_default();
                for s in &delta.sources {
                    entry.insert(s.clone());
                }
            }
        }

        // 3c. Record burst arrival counts per source
        let now_secs = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs_f64();
        for (src, &cnt) in &plan.burst_batch_sources {
            let entry = st.burst_history.entry(src.clone()).or_default();
            entry.push((now_secs, cnt));
            if let Some(burst_cfg) = &self.policy.burst {
                let cutoff = now_secs - (burst_cfg.window_seconds * 2.0).max(60.0);
                entry.retain(|(t, _)| *t >= cutoff);
            }
        }

        // 4. Add quarantine deltas to quarantine index
        let audit_key_bytes = self.audit_key.unwrap_or([0u8; 32]);
        let sig_bytes = from_hex_32(&self.schema_signature).unwrap_or([0u8; 32]);
        for q_delta in &plan.quarantine_deltas {
            let mut perm_class_key = q_delta.class_key.clone();
            for nv in &q_delta.novel_values {
                let perm_code = st.dictionaries[nv.dimension].get_or_insert(&nv.value);
                if perm_class_key[nv.dimension] == nv.provisional_code {
                    perm_class_key[nv.dimension] = perm_code;
                }
            }
            let mut evaluated_vals = Vec::with_capacity(perm_class_key.len());
            for (dim, &code) in perm_class_key.iter().enumerate() {
                evaluated_vals.push(
                    st.dictionaries[dim]
                        .get_value(code)
                        .cloned()
                        .unwrap_or(crate::value::Value::Null),
                );
            }
            let canonical_bytes = encode_canonical_class_bytes(&sig_bytes, &evaluated_vals);
            let class_id = compute_class_id(&audit_key_bytes, &canonical_bytes);
            let mut perm_q_delta = q_delta.clone();
            perm_q_delta.class_key = perm_class_key.clone();
            st.quarantine_index
                .add_delta(&perm_q_delta, class_id.clone());

            // Check if release condition may now hold (LLR-ENG-003, LLR-REC-002)
            if let Some(qc) = st.quarantine_index.classes.get(&perm_class_key) {
                let ready = if is_entity {
                    let (admitted, _hist, _new_ents) = st.trie.evaluate_class_entity_admission(
                        &perm_class_key,
                        &qc.entities,
                        self.policy.k,
                    );
                    admitted
                } else {
                    let trie_count = st.trie.lookup(&perm_class_key);
                    trie_count + qc.row_count >= self.policy.k
                };
                if ready && !candidate_class_ids.iter().any(|c| c == &class_id) {
                    candidate_class_ids.push(class_id);
                }
            }
        }

        // 5. Increment sequence and set watermark
        st.sequence += 1;
        st.watermark = new_watermark.to_string();

        let new_seq = st.sequence;
        if let Some(ref mut s1) = st.stage1 {
            let num_admitted = plan.admitted.as_ref().map(|b| b.num_rows()).unwrap_or(0);
            if num_admitted > 0 {
                let admitted_batch = plan.admitted.as_ref().unwrap();
                let batch_bounds =
                    crate::stage1::compute_batch_bounds(admitted_batch, &self.policy);
                let unit_id = format!("batch_{}", plan.batch_id);
                let new_wm = crate::trie::Watermark {
                    sequence: new_seq,
                    storage_version: new_watermark.to_string(),
                };
                if let Err(e) = s1.extend_with_box(&self.policy, unit_id, batch_bounds, new_wm) {
                    tracing::warn!("Failed to extend Stage 1 with batch bounds: {e}");
                    s1.watermark.sequence = new_seq;
                    s1.watermark.storage_version = new_watermark.to_string();
                }
            } else {
                s1.watermark.sequence = new_seq;
                s1.watermark.storage_version = new_watermark.to_string();
            }
        }

        Ok(candidate_class_ids)
    }

    // -----------------------------------------------------------------
    // Quarantine Management
    // -----------------------------------------------------------------

    pub fn quarantine_load(&self, batch: &RecordBatch) -> Result<usize, CoreError> {
        let num_rows = batch.num_rows();
        if num_rows == 0 {
            return Ok(0);
        }
        let cid_idx = batch.schema().index_of("_aegis_class_id").map_err(|_| {
            CoreError::schema_mismatch("_aegis_class_id", "missing quarantine column")
        })?;
        let rid_idx = batch.schema().index_of("_aegis_row_id").map_err(|_| {
            CoreError::schema_mismatch("_aegis_row_id", "missing quarantine column")
        })?;

        let cid_col = batch.column(cid_idx).as_string::<i32>();
        let rid_col = batch.column(rid_idx).as_string::<i32>();

        let state_col = batch
            .schema()
            .index_of("_aegis_state")
            .ok()
            .map(|i| batch.column(i).as_string::<i32>());
        let reason_col = batch
            .schema()
            .index_of("_aegis_reason")
            .ok()
            .map(|i| batch.column(i).as_string::<i32>());

        let all_qis_present = self
            .policy
            .quasi_identifiers
            .iter()
            .all(|qi| batch.schema().index_of(&qi.column).is_ok());

        let mut st = self.state.write();
        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let mut loaded = 0;

        if all_qis_present {
            let num_qis = self.policy.quasi_identifiers.len();
            let mut normalized_qi_values: Vec<Vec<Value>> = Vec::with_capacity(num_qis);

            for qi in &self.policy.quasi_identifiers {
                let col_idx = batch.schema().index_of(&qi.column).unwrap();
                let col_arr = batch.column(col_idx);
                let raw_vals = ingest_array_column(col_arr, qi.qi_type, &qi.column)?;

                let mut col_vals = Vec::with_capacity(num_rows);
                for v_res in raw_vals {
                    let v = v_res.unwrap_or(Value::Null);
                    let norm = normalize_value(&v, qi.normalize.as_ref()).unwrap_or(Value::Null);
                    let gen =
                        generalize_value(&norm, qi.generalize.as_ref()).unwrap_or(Value::Null);
                    col_vals.push(gen);
                }
                normalized_qi_values.push(col_vals);
            }

            let entity_col_idx = if is_entity {
                self.policy
                    .entity_key
                    .as_ref()
                    .and_then(|ek| batch.schema().index_of(ek).ok())
            } else {
                None
            };

            for r in 0..num_rows {
                if let Some(sc) = state_col {
                    if !sc.value(r).eq_ignore_ascii_case("QUARANTINED") {
                        continue;
                    }
                }
                if let Some(rc) = reason_col {
                    if !rc.value(r).eq_ignore_ascii_case("BELOW_K") {
                        continue;
                    }
                }

                let class_id = cid_col.value(r).to_string();
                let row_id = rid_col.value(r).to_string();

                let mut ck = ClassKey::with_capacity(num_qis);
                for (dim, col_vals) in normalized_qi_values.iter().enumerate() {
                    let perm_code = st.dictionaries[dim].get_or_insert(&col_vals[r]);
                    ck.push(perm_code);
                }

                let mut entities = SmallVec::new();
                if let Some(ek_idx) = entity_col_idx {
                    let col = batch.column(ek_idx);
                    if let Some(ent_id) = crate::entity::extract_entity_token(col, r) {
                        entities.push(ent_id);
                    }
                }

                let qd = QuarantineDelta {
                    class_key: ck,
                    novel_values: Vec::new(),
                    rows: 1,
                    entities,
                    row_ids: vec![row_id],
                };
                st.quarantine_index.add_delta(&qd, class_id);
                loaded += 1;
            }
        } else {
            for r in 0..num_rows {
                if let Some(sc) = state_col {
                    if !sc.value(r).eq_ignore_ascii_case("QUARANTINED") {
                        continue;
                    }
                }
                if let Some(rc) = reason_col {
                    if !rc.value(r).eq_ignore_ascii_case("BELOW_K") {
                        continue;
                    }
                }

                let class_id = cid_col.value(r).to_string();
                let row_id = rid_col.value(r).to_string();

                let ck = st
                    .quarantine_index
                    .class_id_to_key
                    .get(&class_id)
                    .cloned()
                    .unwrap_or_else(|| smallvec::smallvec![r as u32]);

                let qd = QuarantineDelta {
                    class_key: ck,
                    novel_values: Vec::new(),
                    rows: 1,
                    entities: SmallVec::new(),
                    row_ids: vec![row_id],
                };
                st.quarantine_index.add_delta(&qd, class_id);
                loaded += 1;
            }
        }

        Ok(loaded)
    }

    pub fn release_ready(&self, class_ids: Option<&[String]>) -> Result<Vec<String>, CoreError> {
        let st = self.state.read();
        let k = self.policy.k;
        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let mut ready = Vec::new();

        let candidate_cids: Vec<String> = match class_ids {
            Some(ids) => ids.to_vec(),
            None => st
                .quarantine_index
                .class_id_to_key
                .keys()
                .cloned()
                .collect(),
        };

        for cid in candidate_cids {
            if let Some(ck) = st.quarantine_index.class_id_to_key.get(&cid) {
                if let Some(qc) = st.quarantine_index.classes.get(ck) {
                    if is_entity {
                        let (admitted, _hist, _new_ents) =
                            st.trie.evaluate_class_entity_admission(ck, &qc.entities, k);
                        if admitted {
                            ready.push(cid);
                        }
                    } else {
                        let trie_count = st.trie.lookup(ck);
                        if trie_count + qc.row_count >= k {
                            ready.push(cid);
                        }
                    }
                }
            }
        }

        Ok(ready)
    }

    pub fn quarantine_remove(&self, class_id: &str) -> Option<usize> {
        let mut st = self.state.write();
        st.quarantine_index
            .remove_class_by_id(class_id)
            .map(|qc| qc.row_count as usize)
    }

    pub fn quarantine_remove_rows(&self, class_id: &str, row_ids: &[String]) -> usize {
        let mut st = self.state.write();
        st.quarantine_index.remove_rows_for_class(class_id, row_ids)
    }

    // -----------------------------------------------------------------
    // State Accessors
    // -----------------------------------------------------------------

    pub fn watermark(&self) -> String {
        self.state.read().watermark.clone()
    }

    pub fn set_watermark(&self, watermark: &str) {
        let mut st = self.state.write();
        st.watermark = watermark.to_string();
        st.sequence += 1;
    }

    pub fn sequence(&self) -> u64 {
        self.state.read().sequence
    }

    pub fn degraded(&self) -> Option<String> {
        self.state.read().degraded.clone()
    }

    pub fn enter_degraded(&self, reason: &str) {
        self.state.write().degraded = Some(reason.to_string());
    }

    pub fn leave_degraded(&self) {
        self.state.write().degraded = None;
    }

    pub fn metrics(&self) -> HashMap<String, f64> {
        let st = self.state.read();
        let mut m = self.metrics.to_map(
            st.trie.classes(),
            st.trie.memory_bytes(),
            st.degraded.is_some(),
            st.quarantine_index.open_rows(),
        );
        let prov_count: usize = st.provenance_sources.values().map(|s| s.len()).sum();
        let mut prov_bytes = st.provenance_sources.capacity()
            * (std::mem::size_of::<ClassKey>() + std::mem::size_of::<hashbrown::HashSet<String>>());
        for (ck, set) in &st.provenance_sources {
            prov_bytes += ck.capacity() * std::mem::size_of::<u32>();
            prov_bytes += set.capacity() * std::mem::size_of::<String>();
            for s in set {
                prov_bytes += s.capacity();
            }
        }
        m.insert(
            "aegis_provenance_sources_count".to_string(),
            prov_count as f64,
        );
        m.insert(
            "aegis_provenance_memory_bytes".to_string(),
            prov_bytes as f64,
        );
        m.insert(
            "aegis_burst_tracked_sources_count".to_string(),
            st.burst_history.len() as f64,
        );
        m
    }

    pub fn memory_bytes(&self) -> usize {
        let st = self.state.read();
        let mut total = st.trie.memory_bytes();
        for d in &st.dictionaries {
            total += d.len() * 32;
        }
        total += st.quarantine_index.memory_bytes();
        total += st.provenance_sources.capacity()
            * (std::mem::size_of::<ClassKey>() + std::mem::size_of::<hashbrown::HashSet<String>>());
        for (ck, set) in &st.provenance_sources {
            total += ck.capacity() * std::mem::size_of::<u32>();
            total += set.capacity() * std::mem::size_of::<String>();
            for s in set {
                total += s.capacity();
            }
        }
        total
    }

    pub fn policy_hash(&self) -> &str {
        &self.policy_hash
    }

    pub fn schema_signature(&self) -> &str {
        &self.schema_signature
    }
}

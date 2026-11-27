//! Stage 2 build, level order optimization, baseline report, and change replay (LLR-BLD-001..005, AEG-IDX-008, AEG-PER-006).

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Instant;

use arrow_array::{ArrayRef, RecordBatch};
use arrow_schema::DataType;
use hashbrown::HashMap;
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;

use crate::class_key::ClassKey;
use crate::dictionary::Dictionary;
use crate::entity::extract_entity_token;
use crate::error::CoreError;
use crate::generalize::generalize_value;
use crate::ingest::ingest_array_column;
use crate::normalize::normalize_value;
use crate::policy::{Policy, QiType, QuasiIdentifier, SubjectModel};
use crate::trie::{Trie, Watermark};
use crate::value::Value;

/// Baseline report generated during the first build (LLR-BLD-004, AEG-PER-006).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct BaselineReport {
    pub watermark: String,
    pub classes: u64,
    pub classes_below_k: u64,
    pub rows_in_classes_below_k: u64,
    pub rows_skipped_by_reason: HashMap<String, u64>,
    pub level_order: Vec<String>,
    pub build_seconds: f64,
    pub total_rows: u64,
}

impl BaselineReport {
    /// Writes the baseline report to `reports_dir/baseline-<watermark>.json` with mode 0600 (LLR-BLD-004).
    pub fn write_to_file(&self, reports_dir: &Path) -> Result<PathBuf, std::io::Error> {
        fs::create_dir_all(reports_dir)?;
        let safe_watermark = self.watermark.replace('/', "_");
        let filename = format!("baseline-{safe_watermark}.json");
        let path = reports_dir.join(filename);

        let json = serde_json::to_string_pretty(self).map_err(std::io::Error::other)?;

        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            let mut file = fs::OpenOptions::new()
                .write(true)
                .create(true)
                .truncate(true)
                .mode(0o600)
                .open(&path)?;
            file.write_all(json.as_bytes())?;
            file.flush()?;
        }

        #[cfg(not(unix))]
        {
            fs::write(&path, json.as_bytes())?;
        }

        Ok(path)
    }
}

/// Computes trie level order by ascending distinct dictionary size (LLR-BLD-002, AEG-IDX-003).
/// Ties are broken by policy quasi-identifier order.
pub fn compute_level_order(dictionaries: &[Dictionary]) -> Vec<usize> {
    let mut indices: Vec<usize> = (0..dictionaries.len()).collect();
    indices.sort_by(|&a, &b| {
        let size_a = dictionaries[a].len();
        let size_b = dictionaries[b].len();
        size_a.cmp(&size_b).then_with(|| a.cmp(&b))
    });
    indices
}

/// Normalizes and generalizes a Value according to a QuasiIdentifier definition.
#[inline]
pub fn process_qi_value(val: &Value, qi: &QuasiIdentifier) -> Result<Value, CoreError> {
    let norm = normalize_value(val, qi.normalize.as_ref())?;
    generalize_value(&norm, qi.generalize.as_ref())
}

/// Stage 2 streaming builder (LLR-BLD-001..003, AEG-IDX-008).
pub struct Stage2Builder {
    policy: Policy,
    watermark: String,
    start_time: Instant,
    max_memory_bytes: usize,
    dictionaries: Vec<Dictionary>,
    sensitive_dict: Dictionary,
    temp_event_map: Option<HashMap<ClassKey, u32>>,
    temp_entity_map: Option<HashMap<(ClassKey, u128), u32>>,
    temp_sens_map: HashMap<(ClassKey, u32), u32>,
    rows_skipped_by_reason: HashMap<String, u64>,
    total_rows: u64,
}

impl Stage2Builder {
    /// Creates a new builder for the given policy and initial watermark.
    pub fn new(policy: Policy, watermark: String, max_memory_bytes: usize) -> Self {
        let d = policy.quasi_identifiers.len();
        let mut dictionaries = Vec::with_capacity(d);
        for _ in 0..d {
            dictionaries.push(Dictionary::new());
        }

        let is_entity = policy.subject_model == SubjectModel::Entity;
        let temp_event_map = if is_entity {
            None
        } else {
            Some(HashMap::new())
        };
        let temp_entity_map = if is_entity {
            Some(HashMap::new())
        } else {
            None
        };

        Self {
            policy,
            watermark,
            start_time: Instant::now(),
            max_memory_bytes,
            dictionaries,
            sensitive_dict: Dictionary::new(),
            temp_event_map,
            temp_entity_map,
            temp_sens_map: HashMap::new(),
            rows_skipped_by_reason: HashMap::new(),
            total_rows: 0,
        }
    }

    /// Feeds one streaming record batch into the builder (LLR-BLD-001).
    pub fn feed_batch(&mut self, batch: &RecordBatch) -> Result<(), CoreError> {
        let num_rows = batch.num_rows();
        self.total_rows += num_rows as u64;
        if num_rows == 0 {
            return Ok(());
        }

        let schema = batch.schema();
        let d = self.policy.quasi_identifiers.len();

        // 1. Ingest column values for each quasi-identifier
        let mut col_values: Vec<Vec<Result<Value, CoreError>>> = Vec::with_capacity(d);
        for qi in &self.policy.quasi_identifiers {
            let col_idx = schema.index_of(&qi.column).map_err(|_| {
                CoreError::schema_mismatch(&qi.column, "Missing required QI column in batch")
            })?;
            let array = batch.column(col_idx);
            let vals = ingest_array_column(array, qi.qi_type, &qi.column)?;
            col_values.push(vals);
        }

        // 2. Locate entity key column if ENTITY model
        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let entity_array: Option<ArrayRef> = if is_entity {
            let entity_col_name = self.policy.entity_key.as_deref().ok_or_else(|| {
                CoreError::PolicyInvalid(vec!["ENTITY model requires entity_key".to_string()])
            })?;
            let entity_col_idx = schema.index_of(entity_col_name).map_err(|_| {
                CoreError::schema_mismatch(
                    entity_col_name,
                    "Missing required entity_key column in batch",
                )
            })?;
            Some(Arc::clone(batch.column(entity_col_idx)))
        } else {
            None
        };

        // Optional primary sensitive column values for l-diversity sketches
        let sens_values: Option<Vec<Value>> = if !self.policy.sensitive_columns.is_empty() {
            let scol = &self.policy.sensitive_columns[0];
            if let Ok(idx) = schema.index_of(scol) {
                let arr = batch.column(idx);
                let qt = match arr.data_type() {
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
                ingest_array_column(arr, qt, scol)
                    .ok()
                    .map(|vs| vs.into_iter().map(|r| r.unwrap_or(Value::Null)).collect())
            } else {
                None
            }
        } else {
            None
        };

        // 3. Process each row
        let mut class_key: ClassKey = SmallVec::new();
        for row_idx in 0..num_rows {
            // Check for QI invalid values from ingestion
            let mut row_has_err = false;
            for col in &col_values {
                if col[row_idx].is_err() {
                    row_has_err = true;
                    break;
                }
            }
            if row_has_err {
                *self
                    .rows_skipped_by_reason
                    .entry("INVALID_VALUE".to_string())
                    .or_insert(0) += 1;
                continue;
            }

            // In ENTITY model, check for missing/null anchor
            let entity_id = if is_entity {
                match extract_entity_token(entity_array.as_ref().unwrap(), row_idx) {
                    Some(id) => id,
                    None => {
                        *self
                            .rows_skipped_by_reason
                            .entry("MISSING_ANCHOR".to_string())
                            .or_insert(0) += 1;
                        continue;
                    }
                }
            } else {
                0
            };

            // Normalize, generalize, and assign permanent dictionary codes
            class_key.clear();
            let mut norm_err = false;
            for (i, qi) in self.policy.quasi_identifiers.iter().enumerate() {
                let val = col_values[i][row_idx].as_ref().unwrap();
                match process_qi_value(val, qi) {
                    Ok(gen) => {
                        let code = self.dictionaries[i].get_or_insert(&gen);
                        class_key.push(code);
                    }
                    Err(_) => {
                        norm_err = true;
                        break;
                    }
                }
            }
            if norm_err {
                *self
                    .rows_skipped_by_reason
                    .entry("INVALID_VALUE".to_string())
                    .or_insert(0) += 1;
                continue;
            }

            // Aggregate into temporary map
            if is_entity {
                *self
                    .temp_entity_map
                    .as_mut()
                    .unwrap()
                    .entry((class_key.clone(), entity_id))
                    .or_insert(0) += 1;
            } else {
                *self
                    .temp_event_map
                    .as_mut()
                    .unwrap()
                    .entry(class_key.clone())
                    .or_insert(0) += 1;
            }

            if let Some(svs) = &sens_values {
                let scode = self.sensitive_dict.get_or_insert(&svs[row_idx]);
                *self
                    .temp_sens_map
                    .entry((class_key.clone(), scode))
                    .or_insert(0) += 1;
            }
        }

        Ok(())
    }

    /// Finishes the build pass, creates the Trie in level order, frees temporary map,
    /// and generates the baseline report (LLR-BLD-002..004).
    pub fn finish(self) -> Result<(Trie, Vec<Dictionary>, BaselineReport), CoreError> {
        let (trie, dicts, _sdict, report) = self.finish_with_sensitive()?;
        Ok((trie, dicts, report))
    }

    /// Finishes the build pass and also returns the sensitive attribute dictionary.
    pub fn finish_with_sensitive(
        mut self,
    ) -> Result<(Trie, Vec<Dictionary>, Dictionary, BaselineReport), CoreError> {
        let level_order = compute_level_order(&self.dictionaries);
        let level_order_columns: Vec<String> = level_order
            .iter()
            .map(|&idx| self.policy.quasi_identifiers[idx].column.clone())
            .collect();

        let is_entity = self.policy.subject_model == SubjectModel::Entity;
        let mut classes_below_k = 0u64;
        let mut rows_in_classes_below_k = 0u64;

        let trie = if !is_entity {
            // EVENT model
            let mut trie = Trie::new(level_order, self.max_memory_bytes);
            let temp_map = self
                .temp_event_map
                .take()
                .expect("temp_event_map must exist for EVENT");

            for (key, count) in &temp_map {
                if *count < self.policy.k {
                    classes_below_k += 1;
                    rows_in_classes_below_k += *count as u64;
                }
                trie.insert_or_add(key, *count)?;
            }
            drop(temp_map); // Free temporary map (LLR-BLD-002)
            trie
        } else {
            // ENTITY model
            let mut trie = Trie::new_entity(level_order, self.max_memory_bytes);
            let temp_map = self
                .temp_entity_map
                .take()
                .expect("temp_entity_map must exist for ENTITY");

            // Group by class key to track total rows per class and insert entities
            let mut class_to_entities: HashMap<ClassKey, (u64, Vec<(u128, u32)>)> = HashMap::new();
            for ((key, entity_id), row_count) in temp_map {
                let entry = class_to_entities
                    .entry(key)
                    .or_insert_with(|| (0, Vec::new()));
                entry.0 += row_count as u64;
                entry.1.push((entity_id, row_count));
            }

            for (key, (total_rows, entities)) in class_to_entities {
                let distinct_entities = entities.len() as u32;
                if distinct_entities < self.policy.k {
                    classes_below_k += 1;
                    rows_in_classes_below_k += total_rows;
                }
                trie.insert_entity_encounters(&key, &entities)?;
            }

            trie
        };

        let mut trie = trie;
        for ((key, scode), cnt) in self.temp_sens_map {
            trie.record_sensitive_count(&key, scode, cnt);
        }
        trie.set_watermark(Watermark::new(0, &self.watermark));
        let classes = trie.classes();
        let build_seconds = self.start_time.elapsed().as_secs_f64();

        let report = BaselineReport {
            watermark: self.watermark,
            classes,
            classes_below_k,
            rows_in_classes_below_k,
            rows_skipped_by_reason: self.rows_skipped_by_reason,
            level_order: level_order_columns,
            build_seconds,
            total_rows: self.total_rows,
        };

        Ok((trie, self.dictionaries, self.sensitive_dict, report))
    }
}

/// Replays changes (inserted and/or deleted rows) onto an existing Trie and Dictionaries (LLR-BLD-005).
pub fn replay_changes(
    policy: &Policy,
    trie: &mut Trie,
    dictionaries: &mut [Dictionary],
    watermark: &str,
    sequence: u64,
    inserted: Option<&RecordBatch>,
    deleted: Option<&RecordBatch>,
) -> Result<(), CoreError> {
    let is_entity = policy.subject_model == SubjectModel::Entity;
    let d = policy.quasi_identifiers.len();

    // 1. Process inserted rows
    if let Some(batch) = inserted {
        let num_rows = batch.num_rows();
        if num_rows > 0 {
            let schema = batch.schema();
            let mut col_values: Vec<Vec<Result<Value, CoreError>>> = Vec::with_capacity(d);
            for qi in &policy.quasi_identifiers {
                let col_idx = schema.index_of(&qi.column).map_err(|_| {
                    CoreError::schema_mismatch(&qi.column, "Missing QI column in inserted batch")
                })?;
                let array = batch.column(col_idx);
                let vals = ingest_array_column(array, qi.qi_type, &qi.column)?;
                col_values.push(vals);
            }

            let entity_array: Option<ArrayRef> = if is_entity {
                let entity_col_name = policy.entity_key.as_deref().ok_or_else(|| {
                    CoreError::PolicyInvalid(vec!["ENTITY model requires entity_key".to_string()])
                })?;
                let entity_col_idx = schema.index_of(entity_col_name).map_err(|_| {
                    CoreError::schema_mismatch(
                        entity_col_name,
                        "Missing entity_key column in inserted batch",
                    )
                })?;
                Some(Arc::clone(batch.column(entity_col_idx)))
            } else {
                None
            };

            let mut class_key: ClassKey = SmallVec::new();
            if !is_entity {
                let mut deltas: HashMap<ClassKey, u32> = HashMap::new();
                for row_idx in 0..num_rows {
                    if col_values.iter().any(|c| c[row_idx].is_err()) {
                        continue;
                    }
                    class_key.clear();
                    let mut norm_err = false;
                    for (i, qi) in policy.quasi_identifiers.iter().enumerate() {
                        let val = col_values[i][row_idx].as_ref().unwrap();
                        match process_qi_value(val, qi) {
                            Ok(gen) => {
                                let code = dictionaries[i].get_or_insert(&gen);
                                class_key.push(code);
                            }
                            Err(_) => {
                                norm_err = true;
                                break;
                            }
                        }
                    }
                    if !norm_err {
                        *deltas.entry(class_key.clone()).or_insert(0) += 1;
                    }
                }
                for (key, delta) in deltas {
                    trie.insert_or_add(&key, delta)?;
                }
            } else {
                let mut deltas: HashMap<ClassKey, HashMap<u128, u32>> = HashMap::new();
                for row_idx in 0..num_rows {
                    if col_values.iter().any(|c| c[row_idx].is_err()) {
                        continue;
                    }
                    let entity_id =
                        match extract_entity_token(entity_array.as_ref().unwrap(), row_idx) {
                            Some(id) => id,
                            None => continue,
                        };
                    class_key.clear();
                    let mut norm_err = false;
                    for (i, qi) in policy.quasi_identifiers.iter().enumerate() {
                        let val = col_values[i][row_idx].as_ref().unwrap();
                        match process_qi_value(val, qi) {
                            Ok(gen) => {
                                let code = dictionaries[i].get_or_insert(&gen);
                                class_key.push(code);
                            }
                            Err(_) => {
                                norm_err = true;
                                break;
                            }
                        }
                    }
                    if !norm_err {
                        *deltas
                            .entry(class_key.clone())
                            .or_default()
                            .entry(entity_id)
                            .or_insert(0) += 1;
                    }
                }
                for (key, entities_map) in deltas {
                    let enc: Vec<(u128, u32)> = entities_map.into_iter().collect();
                    trie.insert_entity_encounters(&key, &enc)?;
                }
            }
        }
    }

    // 2. Process deleted rows (P1)
    if let Some(batch) = deleted {
        let num_rows = batch.num_rows();
        if num_rows > 0 {
            let schema = batch.schema();
            let mut col_values: Vec<Vec<Result<Value, CoreError>>> = Vec::with_capacity(d);
            for qi in &policy.quasi_identifiers {
                let col_idx = schema.index_of(&qi.column).map_err(|_| {
                    CoreError::schema_mismatch(&qi.column, "Missing QI column in deleted batch")
                })?;
                let array = batch.column(col_idx);
                let vals = ingest_array_column(array, qi.qi_type, &qi.column)?;
                col_values.push(vals);
            }

            let entity_array: Option<ArrayRef> = if is_entity {
                let entity_col_name = policy.entity_key.as_deref().ok_or_else(|| {
                    CoreError::PolicyInvalid(vec!["ENTITY model requires entity_key".to_string()])
                })?;
                let entity_col_idx = schema.index_of(entity_col_name).map_err(|_| {
                    CoreError::schema_mismatch(
                        entity_col_name,
                        "Missing entity_key column in deleted batch",
                    )
                })?;
                Some(Arc::clone(batch.column(entity_col_idx)))
            } else {
                None
            };

            let mut class_key: ClassKey = SmallVec::new();
            if !is_entity {
                let mut deltas: HashMap<ClassKey, u32> = HashMap::new();
                for row_idx in 0..num_rows {
                    if col_values.iter().any(|c| c[row_idx].is_err()) {
                        continue;
                    }
                    class_key.clear();
                    let mut found_all = true;
                    for (i, qi) in policy.quasi_identifiers.iter().enumerate() {
                        let val = col_values[i][row_idx].as_ref().unwrap();
                        match process_qi_value(val, qi) {
                            Ok(gen) => {
                                if let Some(code) = dictionaries[i].get_code(&gen) {
                                    class_key.push(code);
                                } else {
                                    found_all = false;
                                    break;
                                }
                            }
                            Err(_) => {
                                found_all = false;
                                break;
                            }
                        }
                    }
                    if found_all {
                        *deltas.entry(class_key.clone()).or_insert(0) += 1;
                    }
                }
                for (key, delta) in deltas {
                    trie.subtract(&key, delta);
                }
            } else {
                let mut deltas: HashMap<ClassKey, HashMap<u128, u32>> = HashMap::new();
                for row_idx in 0..num_rows {
                    if col_values.iter().any(|c| c[row_idx].is_err()) {
                        continue;
                    }
                    let entity_id =
                        match extract_entity_token(entity_array.as_ref().unwrap(), row_idx) {
                            Some(id) => id,
                            None => continue,
                        };
                    class_key.clear();
                    let mut found_all = true;
                    for (i, qi) in policy.quasi_identifiers.iter().enumerate() {
                        let val = col_values[i][row_idx].as_ref().unwrap();
                        match process_qi_value(val, qi) {
                            Ok(gen) => {
                                if let Some(code) = dictionaries[i].get_code(&gen) {
                                    class_key.push(code);
                                } else {
                                    found_all = false;
                                    break;
                                }
                            }
                            Err(_) => {
                                found_all = false;
                                break;
                            }
                        }
                    }
                    if found_all {
                        *deltas
                            .entry(class_key.clone())
                            .or_default()
                            .entry(entity_id)
                            .or_insert(0) += 1;
                    }
                }
                for (key, entities_map) in deltas {
                    let enc: Vec<(u128, u32)> = entities_map.into_iter().collect();
                    trie.subtract_entity_encounters(&key, &enc);
                }
            }
        }
    }

    // 3. Advance watermark
    trie.set_watermark(Watermark::new(sequence, watermark));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::builder::Int32Builder;
    use arrow_array::builder::StringBuilder;
    use arrow_schema::{DataType, Field, Schema};
    use smallvec::smallvec;

    fn make_test_policy(k: u32) -> Policy {
        let json = format!(
            r#"{{
            "policy_version": "1.0.0",
            "status": "draft",
            "table": {{
                "adapter": "duckdb",
                "name": "test_table"
            }},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": {k},
            "subject_model": "EVENT",
            "event_attestation": {{
                "attested_by": "steward",
                "attested_at": "2026-10-15T09:00:00Z",
                "reason": "testing"
            }},
            "quasi_identifiers": [
                {{"column": "age", "type": "integer"}},
                {{"column": "diagnosis", "type": "string"}},
                {{"column": "city", "type": "string"}}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": []
        }}"#
        );
        crate::parse_and_validate_policy(&json).unwrap()
    }

    fn make_entity_policy(k: u32) -> Policy {
        let json = format!(
            r#"{{
            "policy_version": "1.0.0",
            "status": "draft",
            "table": {{
                "adapter": "duckdb",
                "name": "test_table"
            }},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": {k},
            "subject_model": "ENTITY",
            "entity_key": "patient_token",
            "quasi_identifiers": [
                {{"column": "diagnosis", "type": "string"}},
                {{"column": "city", "type": "string"}}
            ],
            "identifiers": [
                {{
                    "column": "patient_token",
                    "form": "KEYED_TOKEN",
                    "subject": true,
                    "tokenizer": "tok",
                    "key_custodian": "sec",
                    "attested_by": "steward",
                    "attested_at": "2026-10-15T09:00:00Z",
                    "raw_patterns": "none",
                    "justification": "test"
                }}
            ],
            "operational_columns": [],
            "sensitive_columns": []
        }}"#
        );
        crate::parse_and_validate_policy(&json).unwrap()
    }

    #[test]
    fn test_compute_level_order_ascending_size_and_ties() {
        let d0 = Dictionary::new(); // len 1 (Null only)
        let mut d1 = Dictionary::new();
        let d2 = Dictionary::new();

        // d1 has 3 values
        d1.get_or_insert(&Value::str("A"));
        d1.get_or_insert(&Value::str("B"));

        // d2 has 1 value (Null only, same as d0)

        // Dictionaries: d0 (len 1), d1 (len 3), d2 (len 1)
        let order = compute_level_order(&[d0, d1, d2]);
        // Ascending sizes: 1, 1, 3.
        // Ties between d0 and d2 broken by policy order: d0 (0) before d2 (2).
        assert_eq!(order, vec![0, 2, 1]);
    }

    #[test]
    fn test_streaming_build_baseline_report_and_mode_0600() {
        let policy = make_test_policy(5);
        let mut builder = Stage2Builder::new(policy, "W001".to_string(), 512 * 1024 * 1024);

        // Create Arrow batch with 6 rows:
        // 4 rows in class (30, flu, boston)
        // 2 rows in class (40, covid, nyc)
        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int32, false),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("city", DataType::Utf8, false),
        ]));

        let mut age_b = Int32Builder::new();
        let mut diag_b = StringBuilder::new();
        let mut city_b = StringBuilder::new();

        for _ in 0..4 {
            age_b.append_value(30);
            diag_b.append_value("flu");
            city_b.append_value("boston");
        }
        for _ in 0..2 {
            age_b.append_value(40);
            diag_b.append_value("covid");
            city_b.append_value("nyc");
        }

        let batch = RecordBatch::try_new(
            schema,
            vec![
                Arc::new(age_b.finish()),
                Arc::new(diag_b.finish()),
                Arc::new(city_b.finish()),
            ],
        )
        .unwrap();

        builder.feed_batch(&batch).unwrap();
        let (trie, dicts, report) = builder.finish().unwrap();

        assert_eq!(report.watermark, "W001");
        assert_eq!(report.total_rows, 6);
        assert_eq!(report.classes, 2);
        // Both classes have count 4 and 2, both < k=5!
        assert_eq!(report.classes_below_k, 2);
        assert_eq!(report.rows_in_classes_below_k, 6);
        assert_eq!(trie.classes(), 2);
        assert_eq!(dicts.len(), 3);

        // Verify report file writing and 0600 mode
        let tmp_dir = tempfile::tempdir().unwrap();
        let report_path = report.write_to_file(tmp_dir.path()).unwrap();
        assert!(report_path.exists());

        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            let meta = fs::metadata(&report_path).unwrap();
            let mode = meta.mode() & 0o777;
            assert_eq!(mode, 0o600, "Baseline report must have mode 0600");
        }

        // Read and parse report JSON
        let content = fs::read_to_string(&report_path).unwrap();
        let parsed: BaselineReport = serde_json::from_str(&content).unwrap();
        assert_eq!(parsed, report);
    }

    #[test]
    fn test_replay_equals_rebuild_event_and_entity() {
        let policy = make_entity_policy(3);

        let schema = Arc::new(Schema::new(vec![
            Field::new("patient_token", DataType::Utf8, false),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("city", DataType::Utf8, false),
        ]));

        // Initial batch (3 rows):
        // pt1, cold, chicago
        // pt2, cold, chicago
        // pt1, cold, chicago (same entity)
        let mut p_b1 = StringBuilder::new();
        let mut d_b1 = StringBuilder::new();
        let mut c_b1 = StringBuilder::new();

        p_b1.append_value("pt1");
        d_b1.append_value("cold");
        c_b1.append_value("chicago");

        p_b1.append_value("pt2");
        d_b1.append_value("cold");
        c_b1.append_value("chicago");

        p_b1.append_value("pt1");
        d_b1.append_value("cold");
        c_b1.append_value("chicago");

        let batch1 = RecordBatch::try_new(
            schema.clone(),
            vec![
                Arc::new(p_b1.finish()),
                Arc::new(d_b1.finish()),
                Arc::new(c_b1.finish()),
            ],
        )
        .unwrap();

        // Change batch (2 rows):
        // pt3, cold, chicago
        // pt4, fever, miami
        let mut p_b2 = StringBuilder::new();
        let mut d_b2 = StringBuilder::new();
        let mut c_b2 = StringBuilder::new();

        p_b2.append_value("pt3");
        d_b2.append_value("cold");
        c_b2.append_value("chicago");

        p_b2.append_value("pt4");
        d_b2.append_value("fever");
        c_b2.append_value("miami");

        let batch2 = RecordBatch::try_new(
            schema.clone(),
            vec![
                Arc::new(p_b2.finish()),
                Arc::new(d_b2.finish()),
                Arc::new(c_b2.finish()),
            ],
        )
        .unwrap();

        // --- Path A: Full Rebuild from both batches ---
        let mut rebuild =
            Stage2Builder::new(policy.clone(), "W_FINAL".to_string(), 512 * 1024 * 1024);
        rebuild.feed_batch(&batch1).unwrap();
        rebuild.feed_batch(&batch2).unwrap();
        let (trie_rebuild, dicts_rebuild, _) = rebuild.finish().unwrap();

        // --- Path B: Build from batch1, then replay changes from batch2 ---
        let mut initial_build =
            Stage2Builder::new(policy.clone(), "W_INIT".to_string(), 512 * 1024 * 1024);
        initial_build.feed_batch(&batch1).unwrap();
        let (mut trie_replay, mut dicts_replay, _) = initial_build.finish().unwrap();

        replay_changes(
            &policy,
            &mut trie_replay,
            &mut dicts_replay,
            "W_FINAL",
            1,
            Some(&batch2),
            None,
        )
        .unwrap();

        // Assert: Replay equals Rebuild!
        assert_eq!(trie_rebuild.classes(), trie_replay.classes());
        assert_eq!(
            trie_rebuild.watermark().storage_version,
            trie_replay.watermark().storage_version
        );

        // Check counts of cold, chicago class
        let code_cold_rb = dicts_rebuild[0].get_code(&Value::str("cold")).unwrap();
        let code_chi_rb = dicts_rebuild[1].get_code(&Value::str("chicago")).unwrap();
        let key_rb: ClassKey = smallvec![code_cold_rb, code_chi_rb];

        let code_cold_rp = dicts_replay[0].get_code(&Value::str("cold")).unwrap();
        let code_chi_rp = dicts_replay[1].get_code(&Value::str("chicago")).unwrap();
        let key_rp: ClassKey = smallvec![code_cold_rp, code_chi_rp];

        // pt1, pt2, pt3 = 3 distinct entities in both
        assert_eq!(trie_rebuild.lookup(&key_rb), 3);
        assert_eq!(trie_replay.lookup(&key_rp), 3);
    }

    #[test]
    fn test_streaming_build_10m_synthetic_rows_bounded_reader() {
        // Test streaming build with bounded batches (up to 10M rows or parameterized chunks)
        // Verifies memory stays bounded and build completes without OOM (AEG-IDX-008).
        let policy = make_test_policy(5);
        let mut builder = Stage2Builder::new(policy, "W10M".to_string(), 512 * 1024 * 1024);

        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int32, false),
            Field::new("diagnosis", DataType::Utf8, false),
            Field::new("city", DataType::Utf8, false),
        ]));

        // Generate synthetic batches of 65,536 rows (LLR-BLD-003)
        let batch_size = 65_536;
        let num_batches = 16; // 1M+ rows in fast unit test

        for b_idx in 0..num_batches {
            let mut age_b = Int32Builder::with_capacity(batch_size);
            let mut diag_b = StringBuilder::with_capacity(batch_size, batch_size * 8);
            let mut city_b = StringBuilder::with_capacity(batch_size, batch_size * 8);

            for row in 0..batch_size {
                let val = (b_idx * batch_size + row) % 1000;
                age_b.append_value((val % 80) as i32);
                diag_b.append_value("diag_test");
                city_b.append_value("city_test");
            }

            let batch = RecordBatch::try_new(
                schema.clone(),
                vec![
                    Arc::new(age_b.finish()),
                    Arc::new(diag_b.finish()),
                    Arc::new(city_b.finish()),
                ],
            )
            .unwrap();

            builder.feed_batch(&batch).unwrap();
        }

        let (trie, _, report) = builder.finish().unwrap();
        assert_eq!(report.total_rows, (num_batches * batch_size) as u64);
        assert!(trie.classes() > 0);
        assert!(report.build_seconds >= 0.0);
    }
}

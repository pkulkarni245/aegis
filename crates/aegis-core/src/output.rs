//! Output RecordBatch builders for admitted, quarantined, and spooled rows (LLR-GATE-003, -004, AEG-QUA-002).

use arrow_array::builder::{
    BooleanBuilder, Date32Builder, Decimal128Builder, Float32Builder, Float64Builder, Int16Builder,
    Int32Builder, Int64Builder, Int8Builder, StringBuilder, TimestampMicrosecondBuilder,
    UInt16Builder, UInt32Builder, UInt64Builder, UInt8Builder,
};
use arrow_array::{ArrayRef, RecordBatch, StringArray, UInt32Array};
use arrow_schema::{DataType, Field, Schema, TimeUnit};
use arrow_select::take::take;
use chrono::Utc;
use std::sync::Arc;

use crate::class_key::{compute_class_id, encode_canonical_class_bytes, ClassKey};
use crate::error::CoreError;
use crate::gate::{EvalOptions, RowReason, RowVerdict};
use crate::policy::{compute_schema_signature_bytes, IdentifierForm, OperatingMode, Policy};
use crate::value::Value;
use crate::vault::{encrypt_vault_entry, VaultContext};

/// Holds the output batches built after gate evaluation.
#[derive(Debug, Clone, PartialEq)]
pub struct OutputBatches {
    pub admitted: Option<RecordBatch>,
    pub quarantined: Option<RecordBatch>,
    pub spooled: Option<RecordBatch>,
}

/// Converts a slice of `Value` into an Arrow `ArrayRef` matching the specified `DataType`.
pub fn values_to_arrow_array(
    values: &[Value],
    data_type: &DataType,
) -> Result<ArrayRef, CoreError> {
    match data_type {
        DataType::Utf8 => {
            let mut b = StringBuilder::with_capacity(values.len(), values.len() * 16);
            for v in values {
                match v {
                    Value::Str(s) => b.append_value(s),
                    Value::Null => b.append_null(),
                    other => b.append_value(other.to_string()),
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Int64 => {
            let mut b = Int64Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) => b.append_value(*i),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Int64"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Int32 => {
            let mut b = Int32Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) => b.append_value(*i as i32),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Int32"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Int16 => {
            let mut b = Int16Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) => b.append_value(*i as i16),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Int16"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Int8 => {
            let mut b = Int8Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) => b.append_value(*i as i8),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Int8"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::UInt64 => {
            let mut b = UInt64Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) if *i >= 0 => b.append_value(*i as u64),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to UInt64"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::UInt32 => {
            let mut b = UInt32Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) if *i >= 0 => b.append_value(*i as u32),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to UInt32"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::UInt16 => {
            let mut b = UInt16Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) if *i >= 0 => b.append_value(*i as u16),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to UInt16"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::UInt8 => {
            let mut b = UInt8Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Int(i) if *i >= 0 => b.append_value(*i as u8),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to UInt8"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Float64 => {
            let mut b = Float64Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Float(f) => b.append_value(f.as_f64()),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Float64"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Float32 => {
            let mut b = Float32Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Float(f) => b.append_value(f.as_f64() as f32),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Float32"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Boolean => {
            let mut b = BooleanBuilder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Bool(bv) => b.append_value(*bv),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Boolean"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Date32 => {
            let mut b = Date32Builder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Date(d) => b.append_value(*d),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Date32"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        DataType::Timestamp(unit, tz) => {
            let mut b = TimestampMicrosecondBuilder::with_capacity(values.len());
            for v in values {
                match v {
                    Value::Timestamp(ts) => {
                        let micros = match unit {
                            TimeUnit::Second => *ts * 1_000_000,
                            TimeUnit::Millisecond => *ts * 1_000,
                            TimeUnit::Microsecond => *ts,
                            TimeUnit::Nanosecond => *ts / 1_000,
                        };
                        b.append_value(micros);
                    }
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Timestamp"
                        )))
                    }
                }
            }
            let mut arr = b.finish();
            if let Some(tz_str) = tz {
                arr = arr.with_timezone(tz_str.clone());
            }
            Ok(Arc::new(arr))
        }
        DataType::Decimal128(precision, scale) => {
            let mut b = Decimal128Builder::with_capacity(values.len())
                .with_data_type(DataType::Decimal128(*precision, *scale));
            for v in values {
                match v {
                    Value::Decimal(d, _) => b.append_value(*d),
                    Value::Null => b.append_null(),
                    other => {
                        return Err(CoreError::InvalidValue(format!(
                            "Cannot convert {other:?} to Decimal128"
                        )))
                    }
                }
            }
            Ok(Arc::new(b.finish()))
        }
        other => Err(CoreError::InvalidValue(format!(
            "Unsupported data type for evaluated QI values: {other:?}"
        ))),
    }
}

/// Builds the admitted, quarantined, and spooled output RecordBatches.
#[allow(clippy::too_many_arguments)]
pub fn build_output_batches(
    input_batch: &RecordBatch,
    batch_id: &str,
    policy: &Policy,
    policy_hash: &str,
    audit_key: Option<&[u8]>,
    row_verdicts: &[RowVerdict],
    row_reasons: &[RowReason],
    evaluated_qi_values: &[Option<Vec<Value>>],
    class_keys: &[Option<ClassKey>],
    options: &EvalOptions,
) -> Result<OutputBatches, CoreError> {
    build_output_batches_with_vault(
        input_batch,
        batch_id,
        policy,
        policy_hash,
        audit_key,
        row_verdicts,
        row_reasons,
        evaluated_qi_values,
        None,
        class_keys,
        options,
        None,
    )
}

/// Builds the admitted, quarantined, and spooled output RecordBatches with optional
/// encrypted raw-QI vault envelopes (`_aegis_raw_vault`) on quarantined rows.
#[allow(clippy::too_many_arguments)]
pub fn build_output_batches_with_vault(
    input_batch: &RecordBatch,
    batch_id: &str,
    policy: &Policy,
    policy_hash: &str,
    audit_key: Option<&[u8]>,
    row_verdicts: &[RowVerdict],
    row_reasons: &[RowReason],
    evaluated_qi_values: &[Option<Vec<Value>>],
    normalized_qi_values: Option<&[Option<Vec<Value>>]>,
    class_keys: &[Option<ClassKey>],
    options: &EvalOptions,
    vault_ctx: Option<&VaultContext<'_>>,
) -> Result<OutputBatches, CoreError> {
    let num_rows = input_batch.num_rows();
    if num_rows == 0 {
        return Ok(OutputBatches {
            admitted: None,
            quarantined: None,
            spooled: None,
        });
    }

    let is_shadow = policy.mode == OperatingMode::Shadow;

    // Row index partitions
    let (admitted_indices, quarantined_indices, spooled_indices): (
        Vec<usize>,
        Vec<usize>,
        Vec<usize>,
    ) = if is_shadow {
        // In SHADOW mode, all rows in batch are admitted (quarantined and spooled are empty)
        ((0..num_rows).collect(), Vec::new(), Vec::new())
    } else {
        let mut adm = Vec::new();
        let mut qua = Vec::new();
        let mut spl = Vec::new();
        for (i, &v) in row_verdicts.iter().enumerate() {
            match v {
                RowVerdict::Admitted => adm.push(i),
                RowVerdict::Quarantined => qua.push(i),
                RowVerdict::Spooled => spl.push(i),
            }
        }
        (adm, qua, spl)
    };

    // Columns to omit from output (REMOVED and DIRECT_REMOVED identifiers)
    let removed_cols: std::collections::HashSet<&str> = policy
        .identifiers
        .iter()
        .filter(|id| {
            matches!(
                id.form,
                IdentifierForm::Removed | IdentifierForm::DirectRemoved
            )
        })
        .map(|id| id.column.as_str())
        .collect();

    // Map from QI column name to QI index in policy
    let qi_col_to_idx: hashbrown::HashMap<&str, usize> = policy
        .quasi_identifiers
        .iter()
        .enumerate()
        .map(|(idx, qi)| (qi.column.as_str(), idx))
        .collect();

    // 1. Build Admitted batch
    let admitted = if admitted_indices.is_empty() {
        None
    } else {
        let indices_arr = UInt32Array::from_iter_values(admitted_indices.iter().map(|&i| i as u32));
        let mut fields = Vec::new();
        let mut columns = Vec::new();

        for (col_idx, field) in input_batch.schema().fields().iter().enumerate() {
            if removed_cols.contains(field.name().as_str()) {
                continue;
            }

            if let Some(&qi_idx) = qi_col_to_idx.get(field.name().as_str()) {
                if !is_shadow {
                    // In ENFORCE mode: replace QI column with evaluated values
                    let mut vals = Vec::with_capacity(admitted_indices.len());
                    for &orig_idx in &admitted_indices {
                        if let Some(row_vals) = &evaluated_qi_values[orig_idx] {
                            vals.push(row_vals[qi_idx].clone());
                        } else {
                            vals.push(Value::Null);
                        }
                    }
                    let col_arr = values_to_arrow_array(&vals, field.data_type())?;
                    fields.push(field.clone());
                    columns.push(col_arr);
                    continue;
                }
            }

            // Other columns or in SHADOW mode: take original values
            let input_col = input_batch.column(col_idx);
            let col_arr = take(input_col.as_ref(), &indices_arr, None)
                .map_err(|e| CoreError::Internal(format!("Arrow take error: {e}")))?;
            fields.push(field.clone());
            columns.push(col_arr);
        }

        // Add _aegis_batch_id if requested
        if options.batch_id_column && !fields.iter().any(|f| f.name() == "_aegis_batch_id") {
            fields.push(Arc::new(Field::new(
                "_aegis_batch_id",
                DataType::Utf8,
                false,
            )));
            let batch_id_arr = StringArray::from_iter_values(std::iter::repeat_n(
                batch_id,
                admitted_indices.len(),
            ));
            columns.push(Arc::new(batch_id_arr) as ArrayRef);
        }

        let schema = Arc::new(Schema::new(fields));
        Some(RecordBatch::try_new(schema, columns).map_err(|e| {
            CoreError::Internal(format!("Failed to build admitted RecordBatch: {e}"))
        })?)
    };

    // 2. Build Quarantined batch (AUGMENTED layout)
    let quarantined = if quarantined_indices.is_empty() {
        None
    } else {
        let indices_arr =
            UInt32Array::from_iter_values(quarantined_indices.iter().map(|&i| i as u32));
        let mut fields = Vec::new();
        let mut columns = Vec::new();

        // Include protected table columns (with evaluated QI values)
        for (col_idx, field) in input_batch.schema().fields().iter().enumerate() {
            if removed_cols.contains(field.name().as_str()) {
                continue;
            }

            if let Some(&qi_idx) = qi_col_to_idx.get(field.name().as_str()) {
                let mut vals = Vec::with_capacity(quarantined_indices.len());
                for &orig_idx in &quarantined_indices {
                    if let Some(row_vals) = &evaluated_qi_values[orig_idx] {
                        vals.push(row_vals[qi_idx].clone());
                    } else {
                        vals.push(Value::Null);
                    }
                }
                let col_arr = values_to_arrow_array(&vals, field.data_type())?;
                fields.push(field.clone());
                columns.push(col_arr);
            } else {
                let input_col = input_batch.column(col_idx);
                let col_arr = take(input_col.as_ref(), &indices_arr, None)
                    .map_err(|e| CoreError::Internal(format!("Arrow take error: {e}")))?;
                fields.push(field.clone());
                columns.push(col_arr);
            }
        }

        // Add AUGMENTED audit columns (AEG-QUA-002)
        let q_len = quarantined_indices.len();
        let now_micros = Utc::now().timestamp_micros();

        // _aegis_row_id: <batch_id>:<row index>
        let row_ids: Vec<String> = quarantined_indices
            .iter()
            .map(|&orig_idx| format!("{batch_id}:{orig_idx}"))
            .collect();
        fields.push(Arc::new(Field::new("_aegis_row_id", DataType::Utf8, false)));
        columns.push(Arc::new(StringArray::from_iter_values(row_ids)) as ArrayRef);

        // _aegis_batch_id
        if !fields.iter().any(|f| f.name() == "_aegis_batch_id") {
            fields.push(Arc::new(Field::new(
                "_aegis_batch_id",
                DataType::Utf8,
                false,
            )));
            columns.push(Arc::new(StringArray::from_iter_values(std::iter::repeat_n(
                batch_id, q_len,
            ))) as ArrayRef);
        }

        // _aegis_policy_hash
        fields.push(Arc::new(Field::new(
            "_aegis_policy_hash",
            DataType::Utf8,
            false,
        )));
        columns.push(Arc::new(StringArray::from_iter_values(std::iter::repeat_n(
            policy_hash,
            q_len,
        ))) as ArrayRef);

        // _aegis_reason
        let reasons: Vec<&str> = quarantined_indices
            .iter()
            .map(|&orig_idx| row_reasons[orig_idx].as_str())
            .collect();
        fields.push(Arc::new(Field::new("_aegis_reason", DataType::Utf8, false)));
        columns.push(Arc::new(StringArray::from_iter_values(reasons)) as ArrayRef);

        // _aegis_quarantined_at
        fields.push(Arc::new(Field::new(
            "_aegis_quarantined_at",
            DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
            false,
        )));
        let mut q_at_builder = TimestampMicrosecondBuilder::with_capacity(q_len);
        for _ in 0..q_len {
            q_at_builder.append_value(now_micros);
        }
        let q_at_arr = q_at_builder.finish().with_timezone("UTC");
        columns.push(Arc::new(q_at_arr) as ArrayRef);

        // _aegis_class_id
        let schema_sig = compute_schema_signature_bytes(policy);
        let audit_key_32: Option<&[u8; 32]> = audit_key.and_then(|ak| ak.try_into().ok());
        let class_ids: Vec<String> = quarantined_indices
            .iter()
            .map(|&orig_idx| {
                if let (Some(ak_32), Some(vals)) = (audit_key_32, &evaluated_qi_values[orig_idx]) {
                    let canonical = encode_canonical_class_bytes(&schema_sig, vals);
                    compute_class_id(ak_32, &canonical)
                } else if let Some(ck) = &class_keys[orig_idx] {
                    format!("{ck:?}")
                } else {
                    String::new()
                }
            })
            .collect();
        fields.push(Arc::new(Field::new(
            "_aegis_class_id",
            DataType::Utf8,
            false,
        )));
        columns.push(Arc::new(StringArray::from_iter_values(class_ids)) as ArrayRef);

        // _aegis_state
        fields.push(Arc::new(Field::new("_aegis_state", DataType::Utf8, false)));
        columns.push(Arc::new(StringArray::from_iter_values(std::iter::repeat_n(
            "QUARANTINED",
            q_len,
        ))) as ArrayRef);

        // _aegis_released_at
        fields.push(Arc::new(Field::new(
            "_aegis_released_at",
            DataType::Timestamp(TimeUnit::Microsecond, Some("UTC".into())),
            true,
        )));
        let mut rel_at_builder = TimestampMicrosecondBuilder::with_capacity(q_len);
        for _ in 0..q_len {
            rel_at_builder.append_null();
        }
        let rel_at_arr = rel_at_builder.finish().with_timezone("UTC");
        columns.push(Arc::new(rel_at_arr) as ArrayRef);

        // _aegis_release_batch_id
        fields.push(Arc::new(Field::new(
            "_aegis_release_batch_id",
            DataType::Utf8,
            true,
        )));
        let mut rel_b_builder = StringBuilder::with_capacity(q_len, 0);
        for _ in 0..q_len {
            rel_b_builder.append_null();
        }
        columns.push(Arc::new(rel_b_builder.finish()) as ArrayRef);

        // _aegis_raw_vault (opt-in encrypted raw-QI tuple for boundary-shift rescue)
        if policy.quarantine.encrypted_raw_vault {
            fields.push(Arc::new(Field::new(
                "_aegis_raw_vault",
                DataType::Utf8,
                true,
            )));
            let mut vault_builder = StringBuilder::with_capacity(q_len, q_len * 256);
            let now_secs = (now_micros / 1_000_000).max(0) as u64;
            for &orig_idx in &quarantined_indices {
                if let (Some(vctx), Some(norm_rows)) = (vault_ctx, normalized_qi_values) {
                    if let Some(norm_vals) = &norm_rows[orig_idx] {
                        let rid = format!("{batch_id}:{orig_idx}");
                        let enc = encrypt_vault_entry(norm_vals, vctx, &rid, now_secs)?;
                        vault_builder.append_value(enc);
                        continue;
                    }
                }
                vault_builder.append_null();
            }
            columns.push(Arc::new(vault_builder.finish()) as ArrayRef);
        }

        let schema = Arc::new(Schema::new(fields));
        Some(RecordBatch::try_new(schema, columns).map_err(|e| {
            CoreError::Internal(format!("Failed to build quarantined RecordBatch: {e}"))
        })?)
    };

    // 3. Build Spooled batch (original rows)
    let spooled = if spooled_indices.is_empty() {
        None
    } else {
        let indices_arr = UInt32Array::from_iter_values(spooled_indices.iter().map(|&i| i as u32));
        let mut columns = Vec::new();
        for col in input_batch.columns() {
            let col_arr = take(col.as_ref(), &indices_arr, None)
                .map_err(|e| CoreError::Internal(format!("Arrow take error: {e}")))?;
            columns.push(col_arr);
        }
        Some(
            RecordBatch::try_new(input_batch.schema(), columns).map_err(|e| {
                CoreError::Internal(format!("Failed to build spooled RecordBatch: {e}"))
            })?,
        )
    };

    Ok(OutputBatches {
        admitted,
        quarantined,
        spooled,
    })
}

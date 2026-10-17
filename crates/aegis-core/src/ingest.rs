//! Arrow batch ingestion and type coercion (LLR-ING-001..002, LLR-VAL-001..003).

use arrow_array::cast::AsArray;
use arrow_array::types::*;
use arrow_array::{Array, ArrayRef, RecordBatch};
use arrow_schema::{DataType, TimeUnit};
use chrono::NaiveDate;
use std::str::FromStr;

use crate::error::CoreError;
use crate::policy::{Policy, QiType};
use crate::value::Value;

/// Ingested row representation from an Arrow RecordBatch.
#[derive(Clone, Debug, PartialEq)]
pub struct IngestedBatch {
    pub num_rows: usize,
    /// For each row: either the vector of converted QI Values (in policy order)
    /// or a row-level error (e.g. InvalidValue from parsing failure).
    pub rows: Vec<Result<Vec<Value>, CoreError>>,
}

/// Ingest a RecordBatch according to an active Aegis policy.
/// Missing QI columns or unsupported Arrow types raise CoreError::SchemaMismatch immediately (batch refused).
pub fn ingest_record_batch(
    batch: &RecordBatch,
    policy: &Policy,
) -> Result<IngestedBatch, CoreError> {
    let schema = batch.schema();
    let num_rows = batch.num_rows();

    let mut column_values: Vec<Vec<Result<Value, CoreError>>> =
        Vec::with_capacity(policy.quasi_identifiers.len());

    for qi in &policy.quasi_identifiers {
        let col_idx = schema
            .index_of(&qi.column)
            .map_err(|_| CoreError::schema_mismatch(&qi.column, "Missing required QI column"))?;

        let array = batch.column(col_idx);
        let vals = ingest_array_column(array, qi.qi_type, &qi.column)?;
        column_values.push(vals);
    }

    // Pivot column-oriented values to row-oriented values
    let mut rows = Vec::with_capacity(num_rows);
    for row_idx in 0..num_rows {
        let mut row_vals = Vec::with_capacity(policy.quasi_identifiers.len());
        let mut row_err: Option<CoreError> = None;

        for col in &column_values {
            match &col[row_idx] {
                Ok(v) => row_vals.push(v.clone()),
                Err(e) => {
                    row_err = Some(e.clone());
                    break;
                }
            }
        }

        if let Some(err) = row_err {
            rows.push(Err(err));
        } else {
            rows.push(Ok(row_vals));
        }
    }

    Ok(IngestedBatch { num_rows, rows })
}

/// Ingest a single column array into a vector of per-row Value results.
pub fn ingest_array_column(
    array: &ArrayRef,
    qi_type: QiType,
    col_name: &str,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let len = array.len();
    let data_type = array.data_type();

    match qi_type {
        QiType::String => ingest_string_column(array, data_type, col_name, len),
        QiType::Integer => ingest_integer_column(array, data_type, col_name, len),
        QiType::Float => ingest_float_column(array, data_type, col_name, len),
        QiType::Decimal => ingest_decimal_column(array, data_type, col_name, len),
        QiType::Date => ingest_date_column(array, data_type, col_name, len),
        QiType::Timestamp => ingest_timestamp_column(array, data_type, col_name, len),
        QiType::Boolean => ingest_boolean_column(array, data_type, col_name, len),
    }
}

fn ingest_string_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Utf8 => {
            let str_arr = array.as_string::<i32>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    res.push(Ok(Value::str(str_arr.value(i))));
                }
            }
        }
        DataType::LargeUtf8 => {
            let str_arr = array.as_string::<i64>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    res.push(Ok(Value::str(str_arr.value(i))));
                }
            }
        }
        DataType::Utf8View => {
            let str_arr = array.as_string_view();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    res.push(Ok(Value::str(str_arr.value(i))));
                }
            }
        }
        DataType::Dictionary(_, value_type)
            if matches!(**value_type, DataType::Utf8 | DataType::LargeUtf8) =>
        {
            let casted = arrow_cast::cast(array, &DataType::Utf8).map_err(|e| {
                CoreError::schema_mismatch(
                    col_name,
                    format!("Failed to cast dictionary column '{col_name}': {e}"),
                )
            })?;
            let str_arr = casted.as_string::<i32>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    res.push(Ok(Value::str(str_arr.value(i))));
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as string but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

fn ingest_integer_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Int8 => {
            let arr = array.as_primitive::<Int8Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i) as i64))
                });
            }
        }
        DataType::Int16 => {
            let arr = array.as_primitive::<Int16Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i) as i64))
                });
            }
        }
        DataType::Int32 => {
            let arr = array.as_primitive::<Int32Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i) as i64))
                });
            }
        }
        DataType::Int64 => {
            let arr = array.as_primitive::<Int64Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i)))
                });
            }
        }
        DataType::UInt8 => {
            let arr = array.as_primitive::<UInt8Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i) as i64))
                });
            }
        }
        DataType::UInt16 => {
            let arr = array.as_primitive::<UInt16Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i) as i64))
                });
            }
        }
        DataType::UInt32 => {
            let arr = array.as_primitive::<UInt32Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::int(arr.value(i) as i64))
                });
            }
        }
        DataType::UInt64 => {
            let arr = array.as_primitive::<UInt64Type>();
            for i in 0..len {
                if arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let u = arr.value(i);
                    if u > i64::MAX as u64 {
                        res.push(Err(CoreError::InvalidValue(format!(
                            "UInt64 value {u} exceeds i64::MAX"
                        ))));
                    } else {
                        res.push(Ok(Value::int(u as i64)));
                    }
                }
            }
        }
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Utf8View => {
            let casted = arrow_cast::cast(array, &DataType::Utf8).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read string column: {e}"))
            })?;
            let str_arr = casted.as_string::<i32>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let s = str_arr.value(i).trim();
                    if s.is_empty() {
                        res.push(Ok(Value::Null));
                    } else {
                        match i64::from_str(s) {
                            Ok(num) => res.push(Ok(Value::int(num))),
                            Err(_) => res.push(Err(CoreError::InvalidValue(format!(
                                "Cannot parse '{s}' as integer"
                            )))),
                        }
                    }
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as integer but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

fn ingest_float_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Float32 => {
            let arr = array.as_primitive::<Float32Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Value::float(arr.value(i) as f64)
                });
            }
        }
        DataType::Float64 => {
            let arr = array.as_primitive::<Float64Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Value::float(arr.value(i))
                });
            }
        }
        DataType::Int8
        | DataType::Int16
        | DataType::Int32
        | DataType::Int64
        | DataType::UInt8
        | DataType::UInt16
        | DataType::UInt32 => {
            let casted = arrow_cast::cast(array, &DataType::Float64).map_err(|e| {
                CoreError::schema_mismatch(
                    col_name,
                    format!("Failed to cast integer to float '{col_name}': {e}"),
                )
            })?;
            let arr = casted.as_primitive::<Float64Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Value::float(arr.value(i))
                });
            }
        }
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Utf8View => {
            let casted = arrow_cast::cast(array, &DataType::Utf8).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read string column: {e}"))
            })?;
            let str_arr = casted.as_string::<i32>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let s = str_arr.value(i).trim();
                    if s.is_empty() {
                        res.push(Ok(Value::Null));
                    } else {
                        match f64::from_str(s) {
                            Ok(num) => res.push(Value::float(num)),
                            Err(_) => res.push(Err(CoreError::InvalidValue(format!(
                                "Cannot parse '{s}' as float"
                            )))),
                        }
                    }
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as float but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

fn ingest_decimal_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Decimal128(_precision, scale) => {
            let arr = array.as_primitive::<Decimal128Type>();
            let scale_u8 = *scale as u8;
            for i in 0..len {
                if arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    res.push(Ok(Value::decimal(arr.value(i), scale_u8)));
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as decimal but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

fn ingest_date_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Date32 => {
            let arr = array.as_primitive::<Date32Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::date(arr.value(i)))
                });
            }
        }
        DataType::Date64 => {
            let arr = array.as_primitive::<Date64Type>();
            for i in 0..len {
                if arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let days = (arr.value(i) / 86_400_000) as i32;
                    res.push(Ok(Value::date(days)));
                }
            }
        }
        DataType::Timestamp(unit, _) => {
            let (mult_to_sec, div_from_sec): (i64, i64) = match unit {
                TimeUnit::Second => (1, 86_400),
                TimeUnit::Millisecond => (1, 86_400_000),
                TimeUnit::Microsecond => (1, 86_400_000_000),
                TimeUnit::Nanosecond => (1, 86_400_000_000_000),
            };
            let casted = arrow_cast::cast(array, &DataType::Int64).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read timestamp: {e}"))
            })?;
            let arr = casted.as_primitive::<Int64Type>();
            for i in 0..len {
                if arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let ts = arr.value(i);
                    let days = ((ts * mult_to_sec) / div_from_sec) as i32;
                    res.push(Ok(Value::date(days)));
                }
            }
        }
        DataType::Int32 => {
            let arr = array.as_primitive::<Int32Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::date(arr.value(i)))
                });
            }
        }
        DataType::Int64 => {
            let arr = array.as_primitive::<Int64Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::date(arr.value(i) as i32))
                });
            }
        }
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Utf8View => {
            let casted = arrow_cast::cast(array, &DataType::Utf8).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read string column: {e}"))
            })?;
            let str_arr = casted.as_string::<i32>();
            let epoch = NaiveDate::from_ymd_opt(1970, 1, 1).unwrap();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let s = str_arr.value(i).trim();
                    if s.is_empty() {
                        res.push(Ok(Value::Null));
                    } else {
                        match NaiveDate::parse_from_str(s, "%Y-%m-%d") {
                            Ok(date) => {
                                let days = (date - epoch).num_days() as i32;
                                res.push(Ok(Value::date(days)));
                            }
                            Err(_) => {
                                if let Ok(days) = s.parse::<i32>() {
                                    res.push(Ok(Value::date(days)));
                                } else {
                                    res.push(Err(CoreError::InvalidValue(format!(
                                        "Cannot parse '{s}' as YYYY-MM-DD date"
                                    ))));
                                }
                            }
                        }
                    }
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as date but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

fn ingest_timestamp_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Timestamp(unit, _) => {
            let casted = arrow_cast::cast(array, &DataType::Int64).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read timestamp: {e}"))
            })?;
            let arr = casted.as_primitive::<Int64Type>();
            for i in 0..len {
                if arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let raw = arr.value(i);
                    let micros = match unit {
                        TimeUnit::Second => raw.saturating_mul(1_000_000),
                        TimeUnit::Millisecond => raw.saturating_mul(1_000),
                        TimeUnit::Microsecond => raw,
                        TimeUnit::Nanosecond => raw / 1_000,
                    };
                    res.push(Ok(Value::timestamp(micros)));
                }
            }
        }
        DataType::Int64 => {
            let arr = array.as_primitive::<Int64Type>();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::timestamp(arr.value(i)))
                });
            }
        }
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Utf8View => {
            let casted = arrow_cast::cast(array, &DataType::Utf8).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read string column: {e}"))
            })?;
            let str_arr = casted.as_string::<i32>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let s = str_arr.value(i).trim();
                    if s.is_empty() {
                        res.push(Ok(Value::Null));
                    } else if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(s) {
                        res.push(Ok(Value::timestamp(dt.timestamp_micros())));
                    } else if let Ok(micros) = s.parse::<i64>() {
                        res.push(Ok(Value::timestamp(micros)));
                    } else {
                        res.push(Err(CoreError::InvalidValue(format!(
                            "Cannot parse '{s}' as timestamp"
                        ))));
                    }
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as timestamp but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

fn ingest_boolean_column(
    array: &ArrayRef,
    data_type: &DataType,
    col_name: &str,
    len: usize,
) -> Result<Vec<Result<Value, CoreError>>, CoreError> {
    let mut res = Vec::with_capacity(len);
    match data_type {
        DataType::Boolean => {
            let arr = array.as_boolean();
            for i in 0..len {
                res.push(if arr.is_null(i) {
                    Ok(Value::Null)
                } else {
                    Ok(Value::bool(arr.value(i)))
                });
            }
        }
        DataType::Utf8 | DataType::LargeUtf8 | DataType::Utf8View => {
            let casted = arrow_cast::cast(array, &DataType::Utf8).map_err(|e| {
                CoreError::schema_mismatch(col_name, format!("Failed to read string column: {e}"))
            })?;
            let str_arr = casted.as_string::<i32>();
            for i in 0..len {
                if str_arr.is_null(i) {
                    res.push(Ok(Value::Null));
                } else {
                    let s = str_arr.value(i).trim().to_lowercase();
                    match s.as_str() {
                        "true" | "1" | "t" => res.push(Ok(Value::bool(true))),
                        "false" | "0" | "f" => res.push(Ok(Value::bool(false))),
                        "" => res.push(Ok(Value::Null)),
                        _ => res.push(Err(CoreError::InvalidValue(format!(
                            "Cannot parse '{s}' as boolean"
                        )))),
                    }
                }
            }
        }
        _ => {
            return Err(CoreError::schema_mismatch(
                col_name,
                format!(
                    "Declared as boolean but has unsupported Arrow type {:?}",
                    data_type
                ),
            ));
        }
    }
    Ok(res)
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::*;
    use arrow_schema::{Field, Schema};
    use std::sync::Arc;

    #[test]
    fn test_ingest_primitives_and_coercions() {
        let int_field = Arc::new(Field::new("q_int", DataType::Int32, true));
        let str_field = Arc::new(Field::new("q_str", DataType::Utf8, true));
        let float_field = Arc::new(Field::new("q_float", DataType::Float64, true));
        let bool_str_field = Arc::new(Field::new("q_bool", DataType::Utf8, true));

        let schema = Arc::new(Schema::new(vec![
            int_field.clone(),
            str_field.clone(),
            float_field.clone(),
            bool_str_field.clone(),
        ]));

        let int_arr = Arc::new(Int32Array::from(vec![Some(10), None, Some(30)]));
        let str_arr = Arc::new(StringArray::from(vec![Some("Alice"), Some(""), None]));
        let float_arr = Arc::new(Float64Array::from(vec![
            Some(1.5),
            Some(f64::NAN),
            Some(-0.0),
        ]));
        let bool_arr = Arc::new(StringArray::from(vec![
            Some("True"),
            Some("false"),
            Some("invalid"),
        ]));

        let batch =
            RecordBatch::try_new(schema, vec![int_arr, str_arr, float_arr, bool_arr]).unwrap();

        let policy_json = r#"{
            "policy_version": "1.0.0",
            "status": "approved",
            "table": {"adapter": "memory", "name": "t"},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": 2,
            "subject_model": "EVENT",
            "event_attestation": {"attested_by": "a", "attested_at": "b", "reason": "c"},
            "quasi_identifiers": [
                {"column": "q_int", "type": "integer"},
                {"column": "q_str", "type": "string"},
                {"column": "q_float", "type": "float"},
                {"column": "q_bool", "type": "boolean"}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": []
        }"#;

        let policy = crate::policy::parse_and_validate_policy(policy_json).unwrap();
        let ingested = ingest_record_batch(&batch, &policy).unwrap();

        assert_eq!(ingested.num_rows, 3);

        // Row 0: 10, "Alice", 1.5, true
        let r0 = ingested.rows[0].as_ref().unwrap();
        assert_eq!(r0[0], Value::int(10));
        assert_eq!(r0[1], Value::str("Alice"));
        assert_eq!(r0[2], Value::float(1.5).unwrap());
        assert_eq!(r0[3], Value::bool(true));

        // Row 1: Null, Null (empty string maps to Null), Null (NaN maps to Null), false
        let r1 = ingested.rows[1].as_ref().unwrap();
        assert_eq!(r1[0], Value::Null);
        assert_eq!(r1[1], Value::Null);
        assert_eq!(r1[2], Value::Null);
        assert_eq!(r1[3], Value::bool(false));

        // Row 2: 30, Null, +0.0 (-0.0 normalized to +0.0), Error on "invalid" boolean
        assert!(ingested.rows[2].is_err());
    }

    #[test]
    fn test_missing_column_raises_schema_mismatch() {
        let field = Arc::new(Field::new("other_col", DataType::Int32, true));
        let schema = Arc::new(Schema::new(vec![field]));
        let arr = Arc::new(Int32Array::from(vec![Some(1)]));
        let batch = RecordBatch::try_new(schema, vec![arr]).unwrap();

        let policy_json = r#"{
            "policy_version": "1.0.0",
            "status": "approved",
            "table": {"adapter": "memory", "name": "t"},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": 2,
            "subject_model": "EVENT",
            "event_attestation": {"attested_by": "a", "attested_at": "b", "reason": "c"},
            "quasi_identifiers": [
                {"column": "missing_qi", "type": "integer"}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": []
        }"#;

        let policy = crate::policy::parse_and_validate_policy(policy_json).unwrap();
        let err = ingest_record_batch(&batch, &policy).unwrap_err();
        assert!(matches!(err, CoreError::SchemaMismatch { .. }));
    }

    #[test]
    fn test_ingest_all_qi_types_and_unsupported_types() {
        // Date32, TimestampMicrosecond, Decimal128, UInt64, Utf8 date
        let date_field = Arc::new(Field::new("q_date", DataType::Date32, true));
        let ts_field = Arc::new(Field::new(
            "q_ts",
            DataType::Timestamp(TimeUnit::Microsecond, None),
            true,
        ));
        let dec_field = Arc::new(Field::new("q_dec", DataType::Decimal128(38, 10), true));
        let uint_field = Arc::new(Field::new("q_uint", DataType::UInt64, true));
        let date_str_field = Arc::new(Field::new("q_date_str", DataType::Utf8, true));

        let schema = Arc::new(Schema::new(vec![
            date_field,
            ts_field,
            dec_field,
            uint_field,
            date_str_field,
        ]));

        let date_arr = Arc::new(Date32Array::from(vec![Some(19000), None]));
        let ts_arr = Arc::new(TimestampMicrosecondArray::from(vec![
            Some(1_700_000_000_000_000),
            None,
        ]));
        let dec_arr = Arc::new(Decimal128Array::from(vec![Some(12345), None]));
        let uint_arr = Arc::new(UInt64Array::from(vec![Some(100), Some(u64::MAX)])); // u64::MAX exceeds i64::MAX!
        let date_str_arr = Arc::new(StringArray::from(vec![
            Some("2026-10-16"),
            Some("invalid-date"),
        ]));

        let batch = RecordBatch::try_new(
            schema,
            vec![date_arr, ts_arr, dec_arr, uint_arr, date_str_arr],
        )
        .unwrap();

        let policy_json = r#"{
            "policy_version": "1.0.0",
            "status": "approved",
            "table": {"adapter": "memory", "name": "t"},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": 2,
            "subject_model": "EVENT",
            "event_attestation": {"attested_by": "a", "attested_at": "b", "reason": "c"},
            "quasi_identifiers": [
                {"column": "q_date", "type": "date"},
                {"column": "q_ts", "type": "timestamp"},
                {"column": "q_dec", "type": "decimal"},
                {"column": "q_uint", "type": "integer"},
                {"column": "q_date_str", "type": "date"}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": []
        }"#;

        let policy = crate::policy::parse_and_validate_policy(policy_json).unwrap();
        let ingested = ingest_record_batch(&batch, &policy).unwrap();

        assert_eq!(ingested.num_rows, 2);

        // Row 0 is all valid
        let r0 = ingested.rows[0].as_ref().unwrap();
        assert_eq!(r0[0], Value::date(19000));
        assert_eq!(r0[1], Value::timestamp(1_700_000_000_000_000));
        assert_eq!(r0[2], Value::decimal(12345, 10));
        assert_eq!(r0[3], Value::int(100));
        assert_eq!(r0[4], Value::date(20742));

        // Row 1 has uint overflow and invalid date string -> row error
        assert!(ingested.rows[1].is_err());
    }

    #[test]
    fn test_unsupported_arrow_type_rejected_as_schema_mismatch() {
        let field = Arc::new(Field::new("bad_col", DataType::Boolean, true));
        let schema = Arc::new(Schema::new(vec![field]));
        let arr = Arc::new(BooleanArray::from(vec![Some(true)]));
        let batch = RecordBatch::try_new(schema, vec![arr]).unwrap();

        let policy_json = r#"{
            "policy_version": "1.0.0",
            "status": "approved",
            "table": {"adapter": "memory", "name": "t"},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": 2,
            "subject_model": "EVENT",
            "event_attestation": {"attested_by": "a", "attested_at": "b", "reason": "c"},
            "quasi_identifiers": [
                {"column": "bad_col", "type": "integer"}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": []
        }"#;

        let policy = crate::policy::parse_and_validate_policy(policy_json).unwrap();
        let err = ingest_record_batch(&batch, &policy).unwrap_err();
        assert!(matches!(err, CoreError::SchemaMismatch { .. }));
    }
}

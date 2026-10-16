//! Opt-in generalization and write-through representation (AEG-NRM-005, -006, LLR-GEN-001..004).

use chrono::{Datelike, NaiveDate, TimeZone, Utc};

use crate::error::CoreError;
use crate::policy::{GeneralizeConfig, TruncateUnit, UnmappedAction};
use crate::value::Value;

/// Generalize a normalized Value according to optional GeneralizeConfig rules.
/// Null passes through unchanged (LLR-GEN-004). Returns identity if config is None.
pub fn generalize_value(
    val: &Value,
    config: Option<&GeneralizeConfig>,
) -> Result<Value, CoreError> {
    if val.is_null() {
        return Ok(Value::Null);
    }
    let config = match config {
        Some(c) => c,
        None => return Ok(val.clone()),
    };

    match val {
        Value::Int(i) => generalize_integer(*i, config),
        Value::Float(f) => generalize_float(f.as_f64(), config),
        Value::Date(d) => generalize_date(*d, config),
        Value::Timestamp(ts) => generalize_timestamp(*ts, config),
        Value::Str(s) => generalize_string(s, config),
        other => Ok(other.clone()),
    }
}

fn generalize_integer(v: i64, config: &GeneralizeConfig) -> Result<Value, CoreError> {
    let mut num = v;

    // Top-coding and bottom-coding before binning (LLR-GEN-001)
    if let Some(top) = &config.top_code {
        let t = top.at as i64;
        if num >= t {
            return Ok(Value::int(t));
        }
    }
    if let Some(bottom) = &config.bottom_code {
        let b = bottom.at as i64;
        if num <= b {
            return Ok(Value::int(b));
        }
    }

    // Explicit edges
    if let Some(edges) = &config.edges {
        let v_f = num as f64;
        if v_f < edges[0] {
            if let Some(bottom) = &config.bottom_code {
                return Ok(Value::int(bottom.at as i64));
            } else {
                return Err(CoreError::OutOfDomain(format!(
                    "Value {num} is below minimum edge {}",
                    edges[0]
                )));
            }
        }
        // Largest edge e_i <= v
        let mut chosen = edges[0];
        for &e in edges {
            if e <= v_f {
                chosen = e;
            } else {
                break;
            }
        }
        return Ok(Value::int(chosen as i64));
    }

    // Integer binning
    if let Some(w_f) = config.bin_width {
        let w = w_f as i64;
        if w <= 0 {
            return Err(CoreError::InvalidValue("bin_width must be > 0".to_string()));
        }
        let o = config.origin.unwrap_or(0.0) as i64;
        let diff = num.checked_sub(o).ok_or_else(|| {
            CoreError::OutOfDomain(format!("Integer overflow in binning for value {num}"))
        })?;
        let b = diff.div_euclid(w);
        let binned = o
            .checked_add(b.checked_mul(w).ok_or_else(|| {
                CoreError::OutOfDomain(format!("Integer overflow in binning for value {num}"))
            })?)
            .ok_or_else(|| {
                CoreError::OutOfDomain(format!("Integer overflow in binning for value {num}"))
            })?;
        num = binned;
    }

    Ok(Value::int(num))
}

fn generalize_float(v: f64, config: &GeneralizeConfig) -> Result<Value, CoreError> {
    let mut num = v;

    // Top-coding and bottom-coding (LLR-GEN-001)
    if let Some(top) = &config.top_code {
        if num >= top.at {
            return Value::float(top.at);
        }
    }
    if let Some(bottom) = &config.bottom_code {
        if num <= bottom.at {
            return Value::float(bottom.at);
        }
    }

    // Explicit edges
    if let Some(edges) = &config.edges {
        if num < edges[0] {
            if let Some(bottom) = &config.bottom_code {
                return Value::float(bottom.at);
            } else {
                return Err(CoreError::OutOfDomain(format!(
                    "Float {num} is below minimum edge {}",
                    edges[0]
                )));
            }
        }
        let mut chosen = edges[0];
        for &e in edges {
            if e <= num {
                chosen = e;
            } else {
                break;
            }
        }
        return Value::float(chosen);
    }

    // Float binning
    if let Some(w) = config.bin_width {
        if w <= 0.0 {
            return Err(CoreError::InvalidValue("bin_width must be > 0".to_string()));
        }
        let o = config.origin.unwrap_or(0.0);
        let binned = o + ((num - o) / w).floor() * w;
        num = binned;
    }

    // Rounding (half to even)
    if let Some(decimals) = config.round_decimals {
        let factor = 10f64.powi(decimals as i32);
        num = (num * factor).round_ties_even() / factor;
    }

    Value::float(num)
}

fn generalize_date(days: i32, config: &GeneralizeConfig) -> Result<Value, CoreError> {
    if let Some(unit) = config.truncate {
        let epoch = NaiveDate::from_ymd_opt(1970, 1, 1).unwrap();
        let date = epoch
            .checked_add_signed(chrono::Duration::days(days as i64))
            .ok_or_else(|| CoreError::OutOfDomain("Date overflow in truncation".to_string()))?;

        let truncated = match unit {
            TruncateUnit::Month => NaiveDate::from_ymd_opt(date.year(), date.month(), 1).unwrap(),
            TruncateUnit::Quarter => {
                let q_month = ((date.month0() / 3) * 3) + 1;
                NaiveDate::from_ymd_opt(date.year(), q_month, 1).unwrap()
            }
            TruncateUnit::Year => NaiveDate::from_ymd_opt(date.year(), 1, 1).unwrap(),
            _ => date,
        };

        let trunc_days = (truncated - epoch).num_days() as i32;
        Ok(Value::date(trunc_days))
    } else {
        Ok(Value::date(days))
    }
}

fn generalize_timestamp(micros: i64, config: &GeneralizeConfig) -> Result<Value, CoreError> {
    if let Some(unit) = config.truncate {
        let truncated_micros = match unit {
            TruncateUnit::Hour => micros - micros.rem_euclid(3_600_000_000),
            TruncateUnit::Day => micros - micros.rem_euclid(86_400_000_000),
            TruncateUnit::Month => {
                let dt = Utc.timestamp_micros(micros).single().ok_or_else(|| {
                    CoreError::OutOfDomain("Invalid timestamp in month truncation".to_string())
                })?;
                let trunc_dt = Utc
                    .with_ymd_and_hms(dt.year(), dt.month(), 1, 0, 0, 0)
                    .single()
                    .unwrap();
                trunc_dt.timestamp_micros()
            }
            TruncateUnit::Quarter => {
                let dt = Utc.timestamp_micros(micros).single().ok_or_else(|| {
                    CoreError::OutOfDomain("Invalid timestamp in quarter truncation".to_string())
                })?;
                let q_month = ((dt.month0() / 3) * 3) + 1;
                let trunc_dt = Utc
                    .with_ymd_and_hms(dt.year(), q_month, 1, 0, 0, 0)
                    .single()
                    .unwrap();
                trunc_dt.timestamp_micros()
            }
            TruncateUnit::Year => {
                let dt = Utc.timestamp_micros(micros).single().ok_or_else(|| {
                    CoreError::OutOfDomain("Invalid timestamp in year truncation".to_string())
                })?;
                let trunc_dt = Utc
                    .with_ymd_and_hms(dt.year(), 1, 1, 0, 0, 0)
                    .single()
                    .unwrap();
                trunc_dt.timestamp_micros()
            }
        };
        Ok(Value::timestamp(truncated_micros))
    } else {
        Ok(Value::timestamp(micros))
    }
}

fn generalize_string(s: &str, config: &GeneralizeConfig) -> Result<Value, CoreError> {
    let mut res = s.to_string();

    // String prefix
    if let Some(n) = config.prefix {
        res = res.chars().take(n).collect();
    }

    // Value map
    if let Some(v_map) = &config.value_map {
        if let Some(mapped) = v_map.get(&res) {
            res = mapped.clone();
        } else {
            match config.unmapped.unwrap_or(UnmappedAction::OutOfDomain) {
                UnmappedAction::OutOfDomain => {
                    return Err(CoreError::OutOfDomain(format!(
                        "String '{res}' has no mapping in value_map"
                    )));
                }
                UnmappedAction::Keep => {}
            }
        }
    }

    Ok(Value::str(res))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::policy::CodeLimit;
    use proptest::prelude::*;
    use std::collections::BTreeMap;

    #[test]
    fn test_scenario_s5_integer_bins_and_top_code() {
        // S5: Age 37 with 5-year bins -> 35
        let config = GeneralizeConfig {
            bin_width: Some(5.0),
            origin: Some(0.0),
            top_code: Some(CodeLimit { at: 90.0 }),
            ..Default::default()
        };

        assert_eq!(
            generalize_value(&Value::int(37), Some(&config)).unwrap(),
            Value::int(35)
        );
        assert_eq!(
            generalize_value(&Value::int(35), Some(&config)).unwrap(),
            Value::int(35)
        );
        assert_eq!(
            generalize_value(&Value::int(39), Some(&config)).unwrap(),
            Value::int(35)
        );
        assert_eq!(
            generalize_value(&Value::int(40), Some(&config)).unwrap(),
            Value::int(40)
        );
        // Top-code at 90
        assert_eq!(
            generalize_value(&Value::int(92), Some(&config)).unwrap(),
            Value::int(90)
        );
    }

    #[test]
    fn test_explicit_edges() {
        let config = GeneralizeConfig {
            edges: Some(vec![10.0, 20.0, 50.0, 100.0]),
            bottom_code: Some(CodeLimit { at: 0.0 }),
            ..Default::default()
        };

        assert_eq!(
            generalize_value(&Value::int(5), Some(&config)).unwrap(),
            Value::int(0) // Below min edge -> bottom_code
        );
        assert_eq!(
            generalize_value(&Value::int(15), Some(&config)).unwrap(),
            Value::int(10)
        );
        assert_eq!(
            generalize_value(&Value::int(20), Some(&config)).unwrap(),
            Value::int(20)
        );
        assert_eq!(
            generalize_value(&Value::int(75), Some(&config)).unwrap(),
            Value::int(50)
        );
        assert_eq!(
            generalize_value(&Value::int(150), Some(&config)).unwrap(),
            Value::int(100)
        );
    }

    #[test]
    fn test_date_and_timestamp_truncation() {
        // 2026-10-16 is day 20742 from epoch
        let date_val = Value::date(20742);
        let config_month = GeneralizeConfig {
            truncate: Some(TruncateUnit::Month),
            ..Default::default()
        };
        // 2026-10-01 is day 20727 from epoch
        assert_eq!(
            generalize_value(&date_val, Some(&config_month)).unwrap(),
            Value::date(20727)
        );

        let config_year = GeneralizeConfig {
            truncate: Some(TruncateUnit::Year),
            ..Default::default()
        };
        // 2026-01-01 is day 20454 from epoch
        assert_eq!(
            generalize_value(&date_val, Some(&config_year)).unwrap(),
            Value::date(20454)
        );
    }

    #[test]
    fn test_string_prefix_and_value_map() {
        let config_prefix = GeneralizeConfig {
            prefix: Some(3),
            ..Default::default()
        };
        assert_eq!(
            generalize_value(&Value::str("02138"), Some(&config_prefix)).unwrap(),
            Value::str("021")
        );

        let mut map = BTreeMap::new();
        map.insert("MA".to_string(), "Northeast".to_string());
        map.insert("NY".to_string(), "Northeast".to_string());
        map.insert("CA".to_string(), "West".to_string());

        let config_map = GeneralizeConfig {
            value_map: Some(map),
            unmapped: Some(UnmappedAction::OutOfDomain),
            ..Default::default()
        };

        assert_eq!(
            generalize_value(&Value::str("MA"), Some(&config_map)).unwrap(),
            Value::str("Northeast")
        );
        assert!(generalize_value(&Value::str("TX"), Some(&config_map)).is_err());
    }

    #[test]
    fn test_null_passes_through() {
        let config = GeneralizeConfig {
            bin_width: Some(10.0),
            prefix: Some(2),
            ..Default::default()
        };
        assert_eq!(
            generalize_value(&Value::Null, Some(&config)).unwrap(),
            Value::Null
        );
    }

    proptest! {
        #[test]
        fn test_generalize_idempotency_integer_bins(
            v in -100_000i64..100_000i64,
            w in 1.0f64..100.0f64,
            o in -50.0f64..50.0f64
        ) {
            let config = GeneralizeConfig {
                bin_width: Some(w.floor()),
                origin: Some(o.floor()),
                ..Default::default()
            };
            let val = Value::int(v);
            if let Ok(first) = generalize_value(&val, Some(&config)) {
                let second = generalize_value(&first, Some(&config)).unwrap();
                prop_assert_eq!(first, second);
            }
        }

        #[test]
        fn test_generalize_idempotency_prefix(
            s in "\\PC*",
            prefix in 1usize..10usize
        ) {
            let config = GeneralizeConfig {
                prefix: Some(prefix),
                ..Default::default()
            };
            let val = Value::str(s);
            let first = generalize_value(&val, Some(&config)).unwrap();
            let second = generalize_value(&first, Some(&config)).unwrap();
            prop_assert_eq!(first, second);
        }
    }
}

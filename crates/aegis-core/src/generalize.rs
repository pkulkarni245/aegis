//! Opt-in generalization and write-through representation (AEG-NRM-005, -006, LLR-GEN-001..004).

use arrow_array::{ArrayRef, RecordBatch};
use arrow_schema::Schema;
use chrono::{Datelike, NaiveDate, TimeZone, Utc};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::sync::Arc;

use crate::error::CoreError;
use crate::ingest::ingest_array_column;
use crate::normalize::normalize_value;
use crate::output::values_to_arrow_array;
use crate::policy::{GeneralizeConfig, Policy, TruncateUnit, UnmappedAction};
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

    // Value map (idempotent on already-mapped target categories)
    if let Some(v_map) = &config.value_map {
        if let Some(mapped) = v_map.get(&res) {
            res = mapped.clone();
        } else if !v_map.values().any(|target| target == &res) {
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

/// Classification of a policy transition from `old` to `new` for migration safety.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum TransitionKind {
    Identical,
    PureCoarsening,
    BoundaryShift,
}

/// Per-quasi-identifier transition classification.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct QiTransitionReport {
    pub column: String,
    pub transition: TransitionKind,
    pub reason: String,
}

/// Overall policy transition classification report.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct PolicyTransitionReport {
    pub transition: TransitionKind,
    pub requires_epoch_cutover: bool,
    pub per_qi: Vec<QiTransitionReport>,
    pub summary: String,
}

fn truncate_rank(u: TruncateUnit) -> u8 {
    match u {
        TruncateUnit::Hour => 0,
        TruncateUnit::Day => 1,
        TruncateUnit::Month => 2,
        TruncateUnit::Quarter => 3,
        TruncateUnit::Year => 4,
    }
}

fn is_approx_int_multiple(big: f64, small: f64) -> bool {
    if small <= 0.0 || big < small {
        return false;
    }
    let ratio = big / small;
    (ratio - ratio.round()).abs() < 1e-9
}

fn classify_qi_generalization(
    old_opt: Option<&GeneralizeConfig>,
    new_opt: Option<&GeneralizeConfig>,
) -> (TransitionKind, String) {
    if old_opt == new_opt {
        return (TransitionKind::Identical, "unchanged".to_string());
    }
    let new_cfg = match new_opt {
        Some(c) => c,
        None => {
            return (
                TransitionKind::BoundaryShift,
                "generalization removed (finer than existing)".to_string(),
            )
        }
    };
    let old_cfg = match old_opt {
        Some(c) => c,
        None => {
            return (
                TransitionKind::PureCoarsening,
                "newly added generalization on raw QI".to_string(),
            )
        }
    };

    // Check top_code / bottom_code monotonicity
    let top_ok = match (&old_cfg.top_code, &new_cfg.top_code) {
        (_, None) => old_cfg.top_code.is_none(),
        (None, Some(_)) => true,
        (Some(o), Some(n)) => n.at <= o.at + 1e-9,
    };
    if !top_ok {
        return (
            TransitionKind::BoundaryShift,
            "top_code raised or removed".to_string(),
        );
    }
    let bot_ok = match (&old_cfg.bottom_code, &new_cfg.bottom_code) {
        (_, None) => old_cfg.bottom_code.is_none(),
        (None, Some(_)) => true,
        (Some(o), Some(n)) => n.at >= o.at - 1e-9,
    };
    if !bot_ok {
        return (
            TransitionKind::BoundaryShift,
            "bottom_code lowered or removed".to_string(),
        );
    }

    // Check bin_width / edges combinations
    if old_cfg.edges.is_some() || new_cfg.edges.is_some() {
        match (&old_cfg.edges, &new_cfg.edges) {
            (Some(oe), Some(ne)) => {
                // Pure coarsening iff every new edge is present in old edges (bucket merge)
                let all_in_old = ne.iter().all(|n| oe.iter().any(|o| (o - n).abs() < 1e-9));
                if all_in_old && ne.len() <= oe.len() && (ne[0] - oe[0]).abs() < 1e-9 {
                    return (
                        TransitionKind::PureCoarsening,
                        "edges are a coarsened subset".to_string(),
                    );
                }
                return (
                    TransitionKind::BoundaryShift,
                    "edges introduce new split boundaries".to_string(),
                );
            }
            (None, Some(ne)) => {
                if let Some(ow) = old_cfg.bin_width {
                    let oo = old_cfg.origin.unwrap_or(0.0);
                    let aligned = ne.iter().all(|e| {
                        let q = (e - oo) / ow;
                        (q - q.round()).abs() < 1e-9
                    });
                    if aligned && old_cfg.top_code.is_none() && old_cfg.bottom_code.is_none() {
                        return (
                            TransitionKind::PureCoarsening,
                            "edges align exactly to previous bin_width grid".to_string(),
                        );
                    }
                }
                return (
                    TransitionKind::BoundaryShift,
                    "edges cut across previous bins".to_string(),
                );
            }
            (Some(_), None) => {
                return (
                    TransitionKind::BoundaryShift,
                    "switching from explicit edges to uniform bins".to_string(),
                );
            }
            (None, None) => {}
        }
    }

    if let (Some(ow), Some(nw)) = (old_cfg.bin_width, new_cfg.bin_width) {
        let oo = old_cfg.origin.unwrap_or(0.0);
        let no = new_cfg.origin.unwrap_or(0.0);
        if (oo - no).abs() > 1e-9 || !is_approx_int_multiple(nw, ow) {
            return (
                TransitionKind::BoundaryShift,
                format!("bin_width {ow} (origin {oo}) -> {nw} (origin {no}) is not divisible"),
            );
        }
    } else if old_cfg.bin_width.is_some() && new_cfg.bin_width.is_none() {
        return (
            TransitionKind::BoundaryShift,
            "bin_width removed".to_string(),
        );
    }

    // Check round_decimals
    if let (Some(od), Some(nd)) = (old_cfg.round_decimals, new_cfg.round_decimals) {
        if nd > od {
            return (
                TransitionKind::BoundaryShift,
                format!("round_decimals increased from {od} to {nd}"),
            );
        }
    } else if old_cfg.round_decimals.is_some() && new_cfg.round_decimals.is_none() {
        return (
            TransitionKind::BoundaryShift,
            "round_decimals removed".to_string(),
        );
    }

    // Check temporal truncate
    if let (Some(ot), Some(nt)) = (old_cfg.truncate, new_cfg.truncate) {
        if truncate_rank(nt) < truncate_rank(ot) {
            return (
                TransitionKind::BoundaryShift,
                format!("truncate became finer ({ot:?} -> {nt:?})"),
            );
        }
    } else if old_cfg.truncate.is_some() && new_cfg.truncate.is_none() {
        return (
            TransitionKind::BoundaryShift,
            "truncate removed".to_string(),
        );
    }

    // Check string prefix
    if let (Some(op), Some(np)) = (old_cfg.prefix, new_cfg.prefix) {
        if np > op {
            return (
                TransitionKind::BoundaryShift,
                format!("prefix lengthened from {op} to {np}"),
            );
        }
    } else if old_cfg.prefix.is_some() && new_cfg.prefix.is_none() {
        return (
            TransitionKind::BoundaryShift,
            "prefix truncation removed".to_string(),
        );
    }

    // Check string value_map homomorphism: every old target value must still map consistently
    // (or map via prefix/new value_map) and unmapped cannot be relaxed unless identical.
    if let Some(omap) = &old_cfg.value_map {
        match &new_cfg.value_map {
            None => {
                if new_cfg.prefix.is_none() {
                    return (
                        TransitionKind::BoundaryShift,
                        "value_map removed".to_string(),
                    );
                }
            }
            Some(nmap) => {
                // Every distinct output of omap must appear in nmap (with consistent mapping)
                // or every old key must map identically/coarsen
                let mut target_ok = true;
                for (k, old_target) in omap {
                    if let Some(new_from_old_target) = nmap.get(old_target) {
                        if let Some(new_from_k) = nmap.get(k) {
                            if new_from_k != new_from_old_target {
                                target_ok = false;
                                break;
                            }
                        }
                    } else if nmap.get(k) != Some(old_target) {
                        target_ok = false;
                        break;
                    }
                }
                if !target_ok {
                    return (
                        TransitionKind::BoundaryShift,
                        "value_map does not form a coarsening homomorphism over previous targets"
                            .to_string(),
                    );
                }
            }
        }
    }

    (
        TransitionKind::PureCoarsening,
        "monotone coarsening verified".to_string(),
    )
}

/// Checks whether transitioning from `old` policy to `new` policy is an identical policy,
/// a pure lattice coarsening (`g_new o g_old = g_new`), or a boundary shift requiring an
/// epoch cutover + encrypted raw-QI vault re-binning.
pub fn check_policy_transition(old: &Policy, new: &Policy) -> PolicyTransitionReport {
    let mut per_qi = Vec::new();
    let mut overall = TransitionKind::Identical;

    if old.subject_model != new.subject_model || old.entity_key != new.entity_key {
        return PolicyTransitionReport {
            transition: TransitionKind::BoundaryShift,
            requires_epoch_cutover: true,
            per_qi,
            summary: "Subject model or entity_key changed; requires epoch cutover.".to_string(),
        };
    }

    let old_map: HashMap<&str, &crate::policy::QuasiIdentifier> = old
        .quasi_identifiers
        .iter()
        .map(|q| (q.column.as_str(), q))
        .collect();
    let new_map: HashMap<&str, &crate::policy::QuasiIdentifier> = new
        .quasi_identifiers
        .iter()
        .map(|q| (q.column.as_str(), q))
        .collect();

    // New QIs added (that weren't QIs before) always require epoch cutover unless raw data exists
    for nq in &new.quasi_identifiers {
        match old_map.get(nq.column.as_str()) {
            None => {
                overall = TransitionKind::BoundaryShift;
                per_qi.push(QiTransitionReport {
                    column: nq.column.clone(),
                    transition: TransitionKind::BoundaryShift,
                    reason: "new quasi-identifier added".to_string(),
                });
            }
            Some(oq) => {
                if oq.qi_type != nq.qi_type || oq.normalize != nq.normalize {
                    overall = TransitionKind::BoundaryShift;
                    per_qi.push(QiTransitionReport {
                        column: nq.column.clone(),
                        transition: TransitionKind::BoundaryShift,
                        reason: "type or normalization changed".to_string(),
                    });
                } else {
                    let (tk, reason) =
                        classify_qi_generalization(oq.generalize.as_ref(), nq.generalize.as_ref());
                    if tk == TransitionKind::BoundaryShift {
                        overall = TransitionKind::BoundaryShift;
                    } else if tk == TransitionKind::PureCoarsening
                        && overall == TransitionKind::Identical
                    {
                        overall = TransitionKind::PureCoarsening;
                    }
                    per_qi.push(QiTransitionReport {
                        column: nq.column.clone(),
                        transition: tk,
                        reason,
                    });
                }
            }
        }
    }

    for oq in &old.quasi_identifiers {
        if !new_map.contains_key(oq.column.as_str()) {
            // Dropping a QI from the policy is a coarsening (projection) if schema permits,
            // though stage2 trie structure changes; treat dropping QI as PureCoarsening if k unchanged
            if overall == TransitionKind::Identical {
                overall = TransitionKind::PureCoarsening;
            }
            per_qi.push(QiTransitionReport {
                column: oq.column.clone(),
                transition: TransitionKind::PureCoarsening,
                reason: "quasi-identifier removed (projection coarsening)".to_string(),
            });
        }
    }

    if old.k != new.k {
        if new.k > old.k && overall == TransitionKind::Identical {
            overall = TransitionKind::PureCoarsening;
        } else if new.k < old.k {
            overall = TransitionKind::BoundaryShift;
        }
    }

    let requires_epoch_cutover = overall == TransitionKind::BoundaryShift;
    let summary = match overall {
        TransitionKind::Identical => "Policies share identical generalization lattice.".to_string(),
        TransitionKind::PureCoarsening => {
            "Pure coarsening: safe for in-place table rewrite without epoch cutover.".to_string()
        }
        TransitionKind::BoundaryShift => {
            "Boundary shift detected: requires _aegis_policy_epoch cutover and vault-backed quarantine re-binning.".to_string()
        }
    };

    PolicyTransitionReport {
        transition: overall,
        requires_epoch_cutover,
        per_qi,
        summary,
    }
}

/// Applies `policy` normalization + generalization write-through to all QI columns in a batch.
pub fn transform_batch_qis(batch: &RecordBatch, policy: &Policy) -> Result<RecordBatch, CoreError> {
    let num_rows = batch.num_rows();
    if num_rows == 0 {
        return Ok(batch.clone());
    }
    let qi_map: HashMap<&str, &crate::policy::QuasiIdentifier> = policy
        .quasi_identifiers
        .iter()
        .map(|q| (q.column.as_str(), q))
        .collect();

    let mut fields = Vec::with_capacity(batch.num_columns());
    let mut columns: Vec<ArrayRef> = Vec::with_capacity(batch.num_columns());

    for (idx, field) in batch.schema().fields().iter().enumerate() {
        if let Some(qi) = qi_map.get(field.name().as_str()) {
            let raw_vals = ingest_array_column(batch.column(idx), qi.qi_type, &qi.column)?;
            let mut gen_vals = Vec::with_capacity(num_rows);
            for r in raw_vals {
                let v = r?;
                let norm = normalize_value(&v, qi.normalize.as_ref())?;
                let gen = generalize_value(&norm, qi.generalize.as_ref())?;
                gen_vals.push(gen);
            }
            let arr = values_to_arrow_array(&gen_vals, field.data_type())?;
            fields.push(field.clone());
            columns.push(arr);
        } else {
            fields.push(field.clone());
            columns.push(Arc::clone(batch.column(idx)));
        }
    }

    let schema = Arc::new(Schema::new(fields));
    RecordBatch::try_new(schema, columns)
        .map_err(|e| CoreError::Internal(format!("Failed to build transformed batch: {e}")))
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

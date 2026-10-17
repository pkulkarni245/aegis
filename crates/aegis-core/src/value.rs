//! Values and canonical types for Aegis (LLR-VAL-001..003).

use serde::{Deserialize, Deserializer, Serialize, Serializer};
use std::fmt;

use crate::error::CoreError;

/// Sortable IEEE 754 f64 with total ordering bit pattern.
/// NaN is never stored as an OrderedF64. -0.0 is normalized to +0.0.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct OrderedF64(pub u64);

impl OrderedF64 {
    /// Create an OrderedF64 from a finite f64.
    pub fn from_f64(val: f64) -> Result<Self, CoreError> {
        if val.is_nan() {
            return Err(CoreError::InvalidValue(
                "NaN cannot be stored as OrderedF64".to_string(),
            ));
        }
        if val.is_infinite() {
            return Err(CoreError::InvalidValue(
                "Infinite float is invalid".to_string(),
            ));
        }
        let normalized = if val == 0.0 { 0.0 } else { val };
        Ok(Self(Self::f64_to_sortable_bits(normalized)))
    }

    /// Extract f64 value.
    pub fn as_f64(&self) -> f64 {
        Self::sortable_bits_to_f64(self.0)
    }

    fn f64_to_sortable_bits(val: f64) -> u64 {
        let bits = val.to_bits();
        if bits & (1 << 63) != 0 {
            !bits
        } else {
            bits ^ (1 << 63)
        }
    }

    fn sortable_bits_to_f64(bits: u64) -> f64 {
        let raw = if bits & (1 << 63) != 0 {
            bits ^ (1 << 63)
        } else {
            !bits
        };
        f64::from_bits(raw)
    }
}

impl fmt::Debug for OrderedF64 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.as_f64())
    }
}

impl fmt::Display for OrderedF64 {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.as_f64())
    }
}

impl Serialize for OrderedF64 {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        self.as_f64().serialize(serializer)
    }
}

impl<'de> Deserialize<'de> for OrderedF64 {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: Deserializer<'de>,
    {
        let val = f64::deserialize(deserializer)?;
        OrderedF64::from_f64(val).map_err(serde::de::Error::custom)
    }
}

/// Ordering key for Stage 1 spatial bounds (LLR-VAL-003, AEG-SPA-002).
#[derive(Clone, Copy, Debug, PartialEq, PartialOrd)]
pub enum OrderingKey {
    Int(i64),
    Float(f64),
}

/// A normalized (and possibly generalized) QI value.
/// Null is represented out of band and can never equal a string such as "<NULL>".
#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize, Debug)]
pub enum Value {
    Null,
    Bool(bool),
    Int(i64),
    /// f64 stored as its total-order bit pattern (f64::total_cmp semantics); NaN never stored.
    Float(OrderedF64),
    /// Decimal as (unscaled i128, scale) normalized to the policy scale.
    Decimal(i128, u8),
    /// Days since 1970-01-01.
    Date(i32),
    /// Microseconds since epoch, UTC.
    Timestamp(i64),
    Str(Box<str>),
}

impl Value {
    /// Whether this value represents missing data.
    pub fn is_null(&self) -> bool {
        matches!(self, Value::Null)
    }

    /// Construct a float Value.
    /// NaN maps to Null per LLR-VAL-001. Infinite floats return CoreError::InvalidValue per LLR-VAL-002.
    pub fn float(val: f64) -> Result<Self, CoreError> {
        if val.is_nan() {
            Ok(Value::Null)
        } else if val.is_infinite() {
            Err(CoreError::InvalidValue(
                "Infinite float is invalid".to_string(),
            ))
        } else {
            Ok(Value::Float(OrderedF64::from_f64(val)?))
        }
    }

    /// Construct an integer Value.
    pub fn int(val: i64) -> Self {
        Value::Int(val)
    }

    /// Construct a boolean Value.
    pub fn bool(val: bool) -> Self {
        Value::Bool(val)
    }

    /// Construct a string Value. Empty strings map to Null per LLR-VAL-001.
    pub fn str(val: impl Into<Box<str>>) -> Self {
        let s = val.into();
        if s.is_empty() {
            Value::Null
        } else {
            Value::Str(s)
        }
    }

    /// Construct a date Value.
    pub fn date(days_since_epoch: i32) -> Self {
        Value::Date(days_since_epoch)
    }

    /// Construct a timestamp Value.
    pub fn timestamp(micros_since_epoch: i64) -> Self {
        Value::Timestamp(micros_since_epoch)
    }

    /// Construct a decimal Value.
    pub fn decimal(unscaled: i128, scale: u8) -> Self {
        Value::Decimal(unscaled, scale)
    }

    /// Stage 1 ordering key per LLR-VAL-003.
    /// Int, Date, Timestamp, Bool map to i64; Float and Decimal map to f64. String maps to None.
    pub fn ordering_key(&self) -> Option<OrderingKey> {
        match self {
            Value::Null => None,
            Value::Bool(b) => Some(OrderingKey::Int(if *b { 1 } else { 0 })),
            Value::Int(i) => Some(OrderingKey::Int(*i)),
            Value::Date(d) => Some(OrderingKey::Int(*d as i64)),
            Value::Timestamp(ts) => Some(OrderingKey::Int(*ts)),
            Value::Float(f) => Some(OrderingKey::Float(f.as_f64())),
            Value::Decimal(val, scale) => {
                let div = 10f64.powi(*scale as i32);
                Some(OrderingKey::Float(*val as f64 / div))
            }
            Value::Str(_) => None,
        }
    }
}

impl fmt::Display for Value {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Value::Null => write!(f, "<NULL>"),
            Value::Bool(b) => write!(f, "{b}"),
            Value::Int(i) => write!(f, "{i}"),
            Value::Float(fl) => write!(f, "{fl}"),
            Value::Decimal(val, scale) => {
                let div = 10f64.powi(*scale as i32);
                write!(f, "{}", *val as f64 / div)
            }
            Value::Date(d) => {
                if let Some(date) = chrono::NaiveDate::from_ymd_opt(1970, 1, 1)
                    .and_then(|epoch| epoch.checked_add_signed(chrono::Duration::days(*d as i64)))
                {
                    write!(f, "{}", date.format("%Y-%m-%d"))
                } else {
                    write!(f, "{d}")
                }
            }
            Value::Timestamp(ts) => {
                let secs = ts.div_euclid(1_000_000);
                let subsec_micros = ts.rem_euclid(1_000_000);
                if let Some(dt) =
                    chrono::DateTime::from_timestamp(secs, (subsec_micros * 1000) as u32)
                {
                    write!(f, "{}", dt.to_rfc3339())
                } else {
                    write!(f, "{ts}")
                }
            }
            Value::Str(s) => write!(f, "{s}"),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_ordered_f64_monotonicity_and_neg_zero() {
        let neg_zero = OrderedF64::from_f64(-0.0).unwrap();
        let pos_zero = OrderedF64::from_f64(0.0).unwrap();
        assert_eq!(neg_zero, pos_zero);

        let v1 = OrderedF64::from_f64(-100.5).unwrap();
        let v2 = OrderedF64::from_f64(-0.5).unwrap();
        let v3 = OrderedF64::from_f64(0.0).unwrap();
        let v4 = OrderedF64::from_f64(1.0).unwrap();
        let v5 = OrderedF64::from_f64(100.5).unwrap();

        assert!(v1 < v2);
        assert!(v2 < v3);
        assert!(v3 < v4);
        assert!(v4 < v5);

        assert_eq!(v1.as_f64(), -100.5);
        assert_eq!(v5.as_f64(), 100.5);
    }

    #[test]
    fn test_nan_and_infinity_rules() {
        // LLR-VAL-001: NaN maps to Null
        assert_eq!(Value::float(f64::NAN).unwrap(), Value::Null);

        // LLR-VAL-002: Infinite floats produce error (never become a Value)
        assert!(Value::float(f64::INFINITY).is_err());
        assert!(Value::float(f64::NEG_INFINITY).is_err());
    }

    #[test]
    fn test_ordering_keys() {
        assert_eq!(Value::Null.ordering_key(), None);
        assert_eq!(Value::str("hello").ordering_key(), None);
        assert_eq!(Value::int(42).ordering_key(), Some(OrderingKey::Int(42)));
        assert_eq!(Value::bool(true).ordering_key(), Some(OrderingKey::Int(1)));
        assert_eq!(
            Value::date(19000).ordering_key(),
            Some(OrderingKey::Int(19000))
        );
        assert_eq!(
            Value::timestamp(1600000000).ordering_key(),
            Some(OrderingKey::Int(1600000000))
        );
        assert_eq!(
            Value::float(2.75).unwrap().ordering_key(),
            Some(OrderingKey::Float(2.75))
        );
        assert_eq!(
            Value::decimal(1250, 2).ordering_key(),
            Some(OrderingKey::Float(12.5))
        );
    }
}

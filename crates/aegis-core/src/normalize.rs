//! Normalization pipeline for QI values (AEG-NRM-001..004, -009, LLR-NRM-001..004).

use caseless::default_case_fold_str;
use unicode_normalization::UnicodeNormalization;

use crate::error::CoreError;
use crate::policy::{CaseFoldMode, NormalizeConfig, UnicodeNormMode};
use crate::value::Value;

/// Normalize a Value according to optional NormalizeConfig rules.
pub fn normalize_value(val: &Value, rules: Option<&NormalizeConfig>) -> Result<Value, CoreError> {
    match val {
        Value::Null => Ok(Value::Null),
        Value::Str(s) => normalize_string(s, rules),
        Value::Int(i) => {
            if let Some(rules) = rules {
                if let Some(pad) = rules.zero_pad {
                    if *i < 0 {
                        return Err(CoreError::InvalidValue(
                            "Negative integer cannot be zero-padded".to_string(),
                        ));
                    }
                    let s = format!("{:0>width$}", i, width = pad);
                    return Ok(Value::str(s));
                }
            }
            Ok(Value::Int(*i))
        }
        Value::Float(f) => {
            let f_val = f.as_f64();
            if f_val.is_nan() {
                Ok(Value::Null)
            } else if f_val.is_infinite() {
                Err(CoreError::InvalidValue(
                    "Infinite float is invalid".to_string(),
                ))
            } else {
                let normalized = if f_val == 0.0 { 0.0 } else { f_val };
                Value::float(normalized)
            }
        }
        Value::Date(d) => Ok(Value::Date(*d)),
        Value::Timestamp(ts) => Ok(Value::Timestamp(*ts)),
        Value::Decimal(unscaled, scale) => Ok(Value::Decimal(*unscaled, *scale)),
        Value::Bool(b) => Ok(Value::Bool(*b)),
    }
}

/// Normalize a string value per spec Section 5.1 / LLR-NRM-001.
/// Order: Unicode NFC/NFKC -> Trim -> Collapse internal whitespace -> Case fold -> Zero-pad -> Empty to Null.
pub fn normalize_string(s: &str, rules: Option<&NormalizeConfig>) -> Result<Value, CoreError> {
    // 1. Unicode NFC (or NFKC when unicode = "nfkc")
    let unicode_mode = rules
        .and_then(|r| r.unicode)
        .unwrap_or(UnicodeNormMode::Nfc);

    let norm_unicode: String = match unicode_mode {
        UnicodeNormMode::Nfc => s.nfc().collect(),
        UnicodeNormMode::Nfkc => s.nfkc().collect(),
    };

    // 2. Trim Unicode whitespace at both ends
    let trimmed = norm_unicode.trim();

    // 3. Collapse internal whitespace runs to one ASCII space if collapse_whitespace = true
    let collapsed: String = if rules.and_then(|r| r.collapse_whitespace).unwrap_or(false) {
        let mut result = String::with_capacity(trimmed.len());
        let mut in_whitespace = false;
        for c in trimmed.chars() {
            if c.is_whitespace() {
                if !in_whitespace {
                    result.push(' ');
                    in_whitespace = true;
                }
            } else {
                result.push(c);
                in_whitespace = false;
            }
        }
        result
    } else {
        trimmed.to_string()
    };

    // 4. Unicode default case folding (default: fold)
    let case_mode = rules.and_then(|r| r.case).unwrap_or(CaseFoldMode::Fold);

    let case_folded: String = match case_mode {
        CaseFoldMode::Fold => default_case_fold_str(&collapsed),
        CaseFoldMode::Preserve => collapsed,
    };

    // 5. Zero-padding if zero_pad = Some(n)
    let padded: String = if let Some(pad) = rules.and_then(|r| r.zero_pad) {
        // LLR-NRM-002: Zero-padding applies only when the value consists of ASCII digits
        if !case_folded.is_empty() && !case_folded.chars().all(|c| c.is_ascii_digit()) {
            return Err(CoreError::InvalidValue(format!(
                "Non-digit value '{case_folded}' cannot be zero-padded"
            )));
        }
        if case_folded.len() < pad {
            format!("{:0>width$}", case_folded, width = pad)
        } else {
            case_folded
        }
    } else {
        case_folded
    };

    // 6. Empty result becomes Null (LLR-VAL-001)
    if padded.is_empty() {
        Ok(Value::Null)
    } else {
        Ok(Value::str(padded))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    #[test]
    fn test_trim_and_case_folding() {
        let raw = "   HELLO World   ";
        let norm = normalize_string(raw, None).unwrap();
        assert_eq!(norm, Value::str("hello world"));

        // Preserve case
        let rules = NormalizeConfig {
            case: Some(CaseFoldMode::Preserve),
            ..Default::default()
        };
        let norm_pres = normalize_string(raw, Some(&rules)).unwrap();
        assert_eq!(norm_pres, Value::str("HELLO World"));
    }

    #[test]
    fn test_whitespace_collapse() {
        let raw = "foo \t\n  bar \r  baz";
        let rules = NormalizeConfig {
            collapse_whitespace: Some(true),
            ..Default::default()
        };
        let norm = normalize_string(raw, Some(&rules)).unwrap();
        assert_eq!(norm, Value::str("foo bar baz"));
    }

    #[test]
    fn test_unicode_combining_characters_nfc() {
        // "e" + combining acute accent -> "é"
        let decomposed = "e\u{0301}";
        let norm = normalize_string(decomposed, None).unwrap();
        assert_eq!(norm, Value::str("é"));
    }

    #[test]
    fn test_turkish_dotted_i_case_folding() {
        // Capital dotted I (U+0130) folded
        let dotted_i = "\u{0130}";
        let norm = normalize_string(dotted_i, None).unwrap();
        // default_case_fold_str maps U+0130 to 'i' followed by combining dot U+0307
        assert_eq!(norm, Value::str("i\u{0307}"));
    }

    #[test]
    fn test_zero_padding() {
        let rules = NormalizeConfig {
            zero_pad: Some(5),
            ..Default::default()
        };

        // 2138 -> 02138
        assert_eq!(
            normalize_string("2138", Some(&rules)).unwrap(),
            Value::str("02138")
        );
        // Already 5 digits
        assert_eq!(
            normalize_string("02138", Some(&rules)).unwrap(),
            Value::str("02138")
        );
        // Longer than 5 digits left unchanged per LLR-NRM-002
        assert_eq!(
            normalize_string("123456", Some(&rules)).unwrap(),
            Value::str("123456")
        );
        // Non-digits fail with INVALID_VALUE
        assert!(normalize_string("21a38", Some(&rules)).is_err());
    }

    #[test]
    fn test_empty_string_maps_to_null() {
        assert_eq!(normalize_string("", None).unwrap(), Value::Null);
        assert_eq!(normalize_string("   ", None).unwrap(), Value::Null);
        assert_eq!(normalize_string("\t\n\r", None).unwrap(), Value::Null);
    }

    #[test]
    fn test_reserved_value_literal_null_is_not_value_null() {
        // AEG-NRM-009: literal string "<NULL>" must not equal Value::Null
        let norm = normalize_string("<NULL>", None).unwrap();
        assert_ne!(norm, Value::Null);
        assert_eq!(norm, Value::str("<null>"));
    }

    proptest! {
        #[test]
        fn test_normalization_idempotency(
            s in "\\PC*",
            case in prop_oneof![Just(CaseFoldMode::Fold), Just(CaseFoldMode::Preserve)],
            unicode in prop_oneof![Just(UnicodeNormMode::Nfc), Just(UnicodeNormMode::Nfkc)],
            collapse in proptest::bool::ANY,
            zero_pad in prop_oneof![Just(None), Just(Some(5))]
        ) {
            let rules = NormalizeConfig {
                case: Some(case),
                unicode: Some(unicode),
                collapse_whitespace: Some(collapse),
                zero_pad,
            };

            if let Ok(first) = normalize_string(&s, Some(&rules)) {
                if let Value::Str(ref s1) = first {
                    let second = normalize_string(s1, Some(&rules)).unwrap();
                    prop_assert_eq!(first, second);
                } else if first == Value::Null {
                    // Null remains Null
                    let second = normalize_value(&first, Some(&rules)).unwrap();
                    prop_assert_eq!(first, second);
                }
            }
        }
    }
}

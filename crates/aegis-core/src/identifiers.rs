//! Identifier checks, pattern verification, and token format validation (AEG-PII-004..007, LLR-PII-001..007).

use arrow_array::cast::AsArray;
use arrow_array::{Array, RecordBatch};
use arrow_schema::DataType;
use regex::Regex;
use std::sync::OnceLock;

use crate::error::CoreError;
use crate::policy::{IdentifierForm, Policy, RawPatternsOption, TokenFormat};

/// Checks whether a string matches a US Social Security Number (SSN).
/// Per LLR-PII-003: after removing '-' and spaces, exactly 9 ASCII digits.
pub fn is_ssn(s: &str) -> bool {
    let mut digit_count = 0;
    for &b in s.as_bytes() {
        if b == b'-' || b == b' ' {
            continue;
        }
        if b.is_ascii_digit() {
            digit_count += 1;
        } else {
            return false;
        }
    }
    digit_count == 9
}

/// Checks whether a string matches a phone number (E.164 and NANP).
/// Per LLR-PII-003: after removing spaces, '(', ')', '-', '.' and one leading '+',
/// 10 to 15 ASCII digits.
pub fn is_phone(s: &str) -> bool {
    let mut saw_leading_plus = false;
    let mut digit_count = 0;

    for &b in s.as_bytes() {
        if b == b' ' || b == b'(' || b == b')' || b == b'-' || b == b'.' {
            continue;
        }
        if b == b'+' {
            if digit_count == 0 && !saw_leading_plus {
                saw_leading_plus = true;
                continue;
            } else {
                return false;
            }
        }
        if b.is_ascii_digit() {
            digit_count += 1;
        } else {
            return false;
        }
    }

    (10..=15).contains(&digit_count)
}

/// Checks whether a string matches a credit card number.
/// Per LLR-PII-003: after removing spaces and '-', 13 to 19 ASCII digits passing the Luhn checksum.
pub fn is_card(s: &str) -> bool {
    let mut digits = [0u8; 19];
    let mut count = 0;

    for &b in s.as_bytes() {
        if b == b' ' || b == b'-' {
            continue;
        }
        if b.is_ascii_digit() {
            if count >= 19 {
                return false;
            }
            digits[count] = b - b'0';
            count += 1;
        } else {
            return false;
        }
    }

    if !(13..=19).contains(&count) {
        return false;
    }

    // Luhn algorithm: double every second digit from the right
    let mut sum: u32 = 0;
    let mut double = false;
    for &d in digits[..count].iter().rev() {
        let mut val = d as u32;
        if double {
            val *= 2;
            if val > 9 {
                val -= 9;
            }
        }
        sum += val;
        double = !double;
    }

    sum.is_multiple_of(10)
}

/// Checks whether a string matches an email address.
/// Per LLR-PII-003: matches `^[^@\s]+@[^@\s]+\.[^@\s]+$`.
pub fn is_email(s: &str) -> bool {
    if !s.as_bytes().contains(&b'@') {
        return false;
    }
    static EMAIL_RE: OnceLock<Regex> = OnceLock::new();
    let re = EMAIL_RE
        .get_or_init(|| Regex::new(r"^[^@\s]+@[^@\s]+\.[^@\s]+$").expect("valid email regex"));
    re.is_match(s)
}

/// Validates alphabet constraints for token format.
pub fn is_valid_alphabet(s: &str, alphabet: &str) -> bool {
    match alphabet {
        "hex" => s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')),
        "HEX" => s.bytes().all(|b| matches!(b, b'0'..=b'9' | b'A'..=b'F')),
        "base32" => s.bytes().all(|b| matches!(b, b'A'..=b'Z' | b'2'..=b'7')),
        "base64url" => s
            .bytes()
            .all(|b| matches!(b, b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_')),
        "alnum" => s
            .bytes()
            .all(|b| matches!(b, b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9')),
        _ => false,
    }
}

/// Checks token format requirements (LLR-PII-002).
pub fn check_token_format(val: &str, format: &TokenFormat, regex: Option<&Regex>) -> bool {
    if let Some(re) = regex {
        if !re.is_match(val) {
            return false;
        }
    }

    if let Some(prefix) = &format.prefix {
        if !val.starts_with(prefix) {
            return false;
        }
    }

    if let Some(length) = format.length {
        if val.chars().count() != length {
            return false;
        }
    }

    if let Some(alphabet) = &format.alphabet {
        let body = match &format.prefix {
            Some(p) => {
                if val.starts_with(p) {
                    &val[p.len()..]
                } else {
                    return false;
                }
            }
            None => val,
        };
        if !is_valid_alphabet(body, alphabet) {
            return false;
        }
    }

    true
}

/// Raw pattern check type.
#[derive(Clone, Debug)]
pub enum RawPatternCheck {
    Ssn,
    Email,
    Phone,
    Card,
    Custom { name: String, regex: Regex },
}

impl RawPatternCheck {
    pub fn name(&self) -> String {
        match self {
            RawPatternCheck::Ssn => "raw_pattern:ssn".to_string(),
            RawPatternCheck::Email => "raw_pattern:email".to_string(),
            RawPatternCheck::Phone => "raw_pattern:phone".to_string(),
            RawPatternCheck::Card => "raw_pattern:card".to_string(),
            RawPatternCheck::Custom { name, .. } => {
                if name.starts_with("raw_pattern:") {
                    name.clone()
                } else {
                    format!("raw_pattern:{name}")
                }
            }
        }
    }

    pub fn matches(&self, val: &str) -> bool {
        match self {
            RawPatternCheck::Ssn => is_ssn(val),
            RawPatternCheck::Email => is_email(val),
            RawPatternCheck::Phone => is_phone(val),
            RawPatternCheck::Card => is_card(val),
            RawPatternCheck::Custom { regex, .. } => regex.is_match(val),
        }
    }
}

/// Parse raw pattern configuration for an identifier column.
pub fn parse_raw_patterns(
    opt: Option<&RawPatternsOption>,
) -> Result<Vec<RawPatternCheck>, CoreError> {
    match opt {
        None => Ok(vec![
            RawPatternCheck::Ssn,
            RawPatternCheck::Email,
            RawPatternCheck::Phone,
            RawPatternCheck::Card,
        ]),
        Some(RawPatternsOption::Mode(mode)) => {
            if mode == "none" {
                Ok(Vec::new())
            } else if mode == "default" {
                Ok(vec![
                    RawPatternCheck::Ssn,
                    RawPatternCheck::Email,
                    RawPatternCheck::Phone,
                    RawPatternCheck::Card,
                ])
            } else {
                Err(CoreError::InvalidValue(format!(
                    "Unknown raw_patterns mode '{mode}'"
                )))
            }
        }
        Some(RawPatternsOption::Custom(items)) => {
            let mut checks = Vec::new();
            for item in items {
                if let Some(s) = item.as_str() {
                    match s {
                        "ssn" => checks.push(RawPatternCheck::Ssn),
                        "email" => checks.push(RawPatternCheck::Email),
                        "phone" => checks.push(RawPatternCheck::Phone),
                        "card" => checks.push(RawPatternCheck::Card),
                        other => {
                            return Err(CoreError::InvalidValue(format!(
                                "Unknown default raw pattern check '{other}'"
                            )))
                        }
                    }
                } else if let Some(obj) = item.as_object() {
                    let name = obj.get("name").and_then(|v| v.as_str()).ok_or_else(|| {
                        CoreError::InvalidValue("Custom raw pattern missing 'name'".to_string())
                    })?;
                    let pattern = obj.get("regex").and_then(|v| v.as_str()).ok_or_else(|| {
                        CoreError::InvalidValue("Custom raw pattern missing 'regex'".to_string())
                    })?;
                    let anchored = if pattern.starts_with('^') && pattern.ends_with('$') {
                        pattern.to_string()
                    } else {
                        format!("^(?:{pattern})$")
                    };
                    let re = Regex::new(&anchored).map_err(|e| {
                        CoreError::InvalidValue(format!(
                            "Invalid regex for custom raw pattern '{name}': {e}"
                        ))
                    })?;
                    checks.push(RawPatternCheck::Custom {
                        name: name.to_string(),
                        regex: re,
                    });
                } else {
                    return Err(CoreError::InvalidValue(
                        "Invalid entry in raw_patterns list".to_string(),
                    ));
                }
            }
            Ok(checks)
        }
    }
}

/// Helper to compile format regex with anchoring per LLR-PII-002.
pub fn compile_format_regex(fmt: &TokenFormat) -> Result<Option<Regex>, CoreError> {
    if let Some(pattern) = &fmt.regex {
        let anchored = if pattern.starts_with('^') && pattern.ends_with('$') {
            pattern.clone()
        } else {
            format!("^(?:{pattern})$")
        };
        let re = Regex::new(&anchored).map_err(|e| {
            CoreError::InvalidValue(format!("Invalid token format regex '{pattern}': {e}"))
        })?;
        Ok(Some(re))
    } else {
        Ok(None)
    }
}

/// Column-level scrub verifier.
#[derive(Clone, Debug)]
pub struct ColumnScrubVerifier {
    pub column: String,
    pub form: IdentifierForm,
    pub format: Option<TokenFormat>,
    pub format_regex: Option<Regex>,
    pub raw_patterns: Vec<RawPatternCheck>,
}

/// Identifier verifier compiled for a policy.
#[derive(Clone, Debug)]
pub struct IdentifierVerifier {
    pub columns: Vec<ColumnScrubVerifier>,
}

impl IdentifierVerifier {
    /// Compile an IdentifierVerifier from a policy.
    pub fn compile(policy: &Policy) -> Result<Self, CoreError> {
        let mut columns = Vec::new();

        for id in &policy.identifiers {
            let (format, format_regex, raw_patterns) = match id.form {
                IdentifierForm::DirectRemoved | IdentifierForm::Removed => (None, None, Vec::new()),
                IdentifierForm::KeyedToken | IdentifierForm::Masked => {
                    let fmt_regex = id
                        .format
                        .as_ref()
                        .map(compile_format_regex)
                        .transpose()?
                        .flatten();
                    let raw = parse_raw_patterns(id.raw_patterns.as_ref())?;
                    (id.format.clone(), fmt_regex, raw)
                }
                IdentifierForm::UnkeyedHash => {
                    let raw = parse_raw_patterns(id.raw_patterns.as_ref())?;
                    (None, None, raw)
                }
            };

            columns.push(ColumnScrubVerifier {
                column: id.column.clone(),
                form: id.form,
                format,
                format_regex,
                raw_patterns,
            });
        }

        Ok(Self { columns })
    }

    /// Verifies scrub rules on an Arrow RecordBatch.
    /// Returns any failing (column, check, count) triples.
    /// If enforce is true and any failure occurs, returns CoreError::ScrubVerification.
    pub fn verify_batch(
        &self,
        batch: &RecordBatch,
        enforce: bool,
    ) -> Result<Vec<(String, String, usize)>, CoreError> {
        let mut failures = Vec::new();

        for col_verifier in &self.columns {
            // 1. Check REMOVED columns (LLR-PII-001)
            if matches!(
                col_verifier.form,
                IdentifierForm::Removed | IdentifierForm::DirectRemoved
            ) {
                if let Ok(col_idx) = batch.schema().index_of(&col_verifier.column) {
                    let col = batch.column(col_idx);
                    let non_null_count = col.len() - col.null_count();
                    if non_null_count > 0 {
                        failures.push((
                            col_verifier.column.clone(),
                            "removed_not_null".to_string(),
                            non_null_count,
                        ));
                    }
                }
                continue;
            }

            // 2. Check KEYED_TOKEN, MASKED, and other present columns
            if let Ok(col_idx) = batch.schema().index_of(&col_verifier.column) {
                let col = batch.column(col_idx);
                let mut format_mismatches = 0;
                let mut raw_match_counts = vec![0usize; col_verifier.raw_patterns.len()];

                scan_column_strings(col.as_ref(), |val| {
                    if let Some(fmt) = &col_verifier.format {
                        if !check_token_format(val, fmt, col_verifier.format_regex.as_ref()) {
                            format_mismatches += 1;
                        }
                    }
                    for (idx, check) in col_verifier.raw_patterns.iter().enumerate() {
                        if check.matches(val) {
                            raw_match_counts[idx] += 1;
                        }
                    }
                });

                if format_mismatches > 0 {
                    failures.push((
                        col_verifier.column.clone(),
                        "format_mismatch".to_string(),
                        format_mismatches,
                    ));
                }

                for (idx, count) in raw_match_counts.into_iter().enumerate() {
                    if count > 0 {
                        failures.push((
                            col_verifier.column.clone(),
                            col_verifier.raw_patterns[idx].name(),
                            count,
                        ));
                    }
                }
            }
        }

        if enforce && !failures.is_empty() {
            Err(CoreError::ScrubVerification { failures })
        } else {
            Ok(failures)
        }
    }
}

/// Vectorized iteration over non-null strings in an Arrow array.
/// Inspects raw string buffers without per-value heap allocation.
pub fn scan_column_strings<F>(col: &dyn Array, mut f: F)
where
    F: FnMut(&str),
{
    if let Some(arr) = col.as_string_opt::<i32>() {
        for i in 0..arr.len() {
            if !arr.is_null(i) {
                f(arr.value(i));
            }
        }
    } else if let Some(arr) = col.as_string_opt::<i64>() {
        for i in 0..arr.len() {
            if !arr.is_null(i) {
                f(arr.value(i));
            }
        }
    } else if let Some(arr) = col.as_string_view_opt() {
        for i in 0..arr.len() {
            if !arr.is_null(i) {
                f(arr.value(i));
            }
        }
    } else if let Ok(cast_col) = arrow_cast::cast(col, &DataType::Utf8) {
        if let Some(arr) = cast_col.as_any().downcast_ref::<arrow_array::StringArray>() {
            for i in 0..arr.len() {
                if !arr.is_null(i) {
                    f(arr.value(i));
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use arrow_array::{ArrayRef, Int32Array, RecordBatch, StringArray};
    use arrow_schema::{Field, Schema};
    use std::sync::Arc;

    #[test]
    fn test_is_ssn() {
        assert!(is_ssn("123-45-6789"));
        assert!(is_ssn("123456789"));
        assert!(is_ssn(" 123 45 6789 "));
        assert!(is_ssn("12-34-56-78-9"));

        // Invalid
        assert!(!is_ssn("123-45-678")); // 8 digits
        assert!(!is_ssn("123-45-67890")); // 10 digits
        assert!(!is_ssn("123-45-678a")); // letter
        assert!(!is_ssn(""));
        assert!(!is_ssn("   "));
    }

    #[test]
    fn test_is_phone() {
        assert!(is_phone("+1 (555) 123-4567"));
        assert!(is_phone("(555) 123-4567"));
        assert!(is_phone("555.123.4567"));
        assert!(is_phone("555-123-4567"));
        assert!(is_phone("+44 20 7946 0958"));
        assert!(is_phone("1234567890")); // 10 digits
        assert!(is_phone("123456789012345")); // 15 digits

        // Invalid
        assert!(!is_phone("123-45-6789")); // 9 digits (SSN)
        assert!(!is_phone("1234567890123456")); // 16 digits
        assert!(!is_phone("+1+5551234567")); // two pluses
        assert!(!is_phone("555-abc-4567")); // letters
        assert!(!is_phone(""));
    }

    #[test]
    fn test_is_card_luhn() {
        // Valid Luhn credit card numbers
        assert!(is_card("4532 0151 1283 0366")); // 16 digits Visa
        assert!(is_card("4532-0151-1283-0366"));
        assert!(is_card("4532015112830366"));
        assert!(is_card("378282246310005")); // 15 digits Amex
        assert!(is_card("3782-822463-10005"));

        // Invalid Luhn (check digit altered)
        assert!(!is_card("4532 0151 1283 0367"));
        assert!(!is_card("378282246310006"));

        // Invalid length
        assert!(!is_card("49927398716")); // 11 digits
        assert!(!is_card("12345678901234567890")); // 20 digits
        assert!(!is_card("4532-0151-1283-036A")); // non-digit
    }

    #[test]
    fn test_is_email() {
        assert!(is_email("user@example.com"));
        assert!(is_email("first.last+tag@sub.domain.org"));
        assert!(is_email("patient_123@hospital.clinic.net"));

        // Invalid
        assert!(!is_email("plainaddress"));
        assert!(!is_email("@missinguser.com"));
        assert!(!is_email("user@.com"));
        assert!(!is_email("user@com."));
        assert!(!is_email("user @example.com"));
    }

    #[test]
    fn test_token_format_alphabets() {
        assert!(is_valid_alphabet("0123456789abcdef", "hex"));
        assert!(!is_valid_alphabet("0123456789ABCDEF", "hex"));

        assert!(is_valid_alphabet("0123456789ABCDEF", "HEX"));
        assert!(!is_valid_alphabet("0123456789abcdef", "HEX"));

        assert!(is_valid_alphabet("ABCDEFGH234567", "base32"));
        assert!(!is_valid_alphabet("ABCDEFGH189", "base32"));

        assert!(is_valid_alphabet("abc-ABC_123", "base64url"));
        assert!(!is_valid_alphabet("abc+ABC/123", "base64url"));

        assert!(is_valid_alphabet("abcABC123", "alnum"));
        assert!(!is_valid_alphabet("abc_123", "alnum"));
    }

    #[test]
    fn test_check_token_format() {
        let fmt = TokenFormat {
            regex: None,
            prefix: Some("tok_".to_string()),
            length: Some(12),
            alphabet: Some("hex".to_string()),
        };
        assert!(check_token_format("tok_01234567", &fmt, None));
        assert!(!check_token_format("tok_0123456G", &fmt, None)); // non-hex
        assert!(!check_token_format("tok_01234", &fmt, None)); // wrong length
        assert!(!check_token_format("usr_01234567", &fmt, None)); // wrong prefix
    }

    #[test]
    fn test_removed_column_check() {
        let policy_json = r#"{
  "policy_version": "1.0.0",
  "status": "approved",
  "table": {"adapter": "memory", "name": "patients"},
  "integration_mode": "SDK",
  "mode": "ENFORCE",
  "enforcement": {
    "approved_by": "steward",
    "approved_at": "2026-10-16T12:00:00Z",
    "strict_enforcement": true
  },
  "k": 5,
  "subject_model": "EVENT",
  "event_attestation": {
    "attested_by": "steward",
    "attested_at": "2026-10-16T12:00:00Z",
    "reason": "audit"
  },
  "quasi_identifiers": [{"column": "age", "type": "integer"}],
  "identifiers": [{"column": "ssn", "form": "REMOVED"}],
  "operational_columns": [],
  "sensitive_columns": []
}"#;
        let policy = crate::parse_and_validate_policy(policy_json).unwrap();
        let verifier = IdentifierVerifier::compile(&policy).unwrap();

        // 1. Absent column passes
        let schema_absent = Arc::new(Schema::new(vec![Field::new("age", DataType::Int32, true)]));
        let batch_absent = RecordBatch::try_new(
            schema_absent,
            vec![Arc::new(Int32Array::from(vec![20, 25])) as ArrayRef],
        )
        .unwrap();
        assert!(verifier.verify_batch(&batch_absent, true).is_ok());

        // 2. All-null column passes
        let schema_null = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int32, true),
            Field::new("ssn", DataType::Utf8, true),
        ]));
        let batch_null = RecordBatch::try_new(
            schema_null,
            vec![
                Arc::new(Int32Array::from(vec![20, 25])) as ArrayRef,
                Arc::new(StringArray::from(vec![
                    None as Option<&str>,
                    None as Option<&str>,
                ])) as ArrayRef,
            ],
        )
        .unwrap();
        assert!(verifier.verify_batch(&batch_null, true).is_ok());

        // 3. Non-null column fails with removed_not_null
        let schema_present = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int32, true),
            Field::new("ssn", DataType::Utf8, true),
        ]));
        let batch_present = RecordBatch::try_new(
            schema_present,
            vec![
                Arc::new(Int32Array::from(vec![20, 25])) as ArrayRef,
                Arc::new(StringArray::from(vec![Some("123"), None])) as ArrayRef,
            ],
        )
        .unwrap();
        let err = verifier.verify_batch(&batch_present, true).unwrap_err();
        match err {
            CoreError::ScrubVerification { failures } => {
                assert_eq!(failures.len(), 1);
                assert_eq!(
                    failures[0],
                    ("ssn".to_string(), "removed_not_null".to_string(), 1)
                );
            }
            _ => panic!("Expected ScrubVerification error"),
        }
    }

    #[test]
    fn test_scenario_s9_raw_ssn_refuses_batch() {
        let policy_json = r#"{
  "policy_version": "1.0.0",
  "status": "approved",
  "table": {"adapter": "memory", "name": "patients"},
  "integration_mode": "SDK",
  "mode": "ENFORCE",
  "enforcement": {
    "approved_by": "steward",
    "approved_at": "2026-10-16T12:00:00Z",
    "strict_enforcement": true
  },
  "k": 5,
  "subject_model": "EVENT",
  "event_attestation": {
    "attested_by": "steward",
    "attested_at": "2026-10-16T12:00:00Z",
    "reason": "audit"
  },
  "quasi_identifiers": [{"column": "age", "type": "integer"}],
  "identifiers": [
    {
      "column": "token_col",
      "form": "KEYED_TOKEN",
      "tokenizer": "vault_v1",
      "key_custodian": "secops",
      "attested_by": "steward",
      "attested_at": "2026-10-16T12:00:00Z",
      "format": {
        "prefix": "tok_",
        "length": 12,
        "alphabet": "hex"
      }
    }
  ],
  "operational_columns": [],
  "sensitive_columns": []
}"#;
        let policy = crate::parse_and_validate_policy(policy_json).unwrap();
        let verifier = IdentifierVerifier::compile(&policy).unwrap();

        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int32, true),
            Field::new("token_col", DataType::Utf8, true),
        ]));

        // Batch with one raw SSN: "123-45-6789"
        let batch = RecordBatch::try_new(
            schema,
            vec![
                Arc::new(Int32Array::from(vec![20, 25])) as ArrayRef,
                Arc::new(StringArray::from(vec![
                    Some("tok_01234567"),
                    Some("123-45-6789"),
                ])) as ArrayRef,
            ],
        )
        .unwrap();

        let err = verifier.verify_batch(&batch, true).unwrap_err();
        match err {
            CoreError::ScrubVerification { ref failures } => {
                // Must have format_mismatch (count 1) and raw_pattern:ssn (count 1)
                assert_eq!(
                    failures[0],
                    ("token_col".to_string(), "format_mismatch".to_string(), 1)
                );
                assert_eq!(
                    failures[1],
                    ("token_col".to_string(), "raw_pattern:ssn".to_string(), 1)
                );

                // Verification of NO DATA LEAKAGE:
                let err_msg = format!("{err}");
                assert!(!err_msg.contains("123-45-6789"));
                assert!(!err_msg.contains("tok_01234567"));
            }
            _ => panic!("Expected ScrubVerification error"),
        }
    }

    #[test]
    fn test_false_hit_configuration() {
        // When 9-digit order numbers are in a column, policy can exclude ssn
        let policy_json = r#"{
  "policy_version": "1.0.0",
  "status": "approved",
  "table": {"adapter": "memory", "name": "orders"},
  "integration_mode": "SDK",
  "mode": "ENFORCE",
  "enforcement": {
    "approved_by": "steward",
    "approved_at": "2026-10-16T12:00:00Z",
    "strict_enforcement": true
  },
  "k": 5,
  "subject_model": "EVENT",
  "event_attestation": {
    "attested_by": "steward",
    "attested_at": "2026-10-16T12:00:00Z",
    "reason": "audit"
  },
  "quasi_identifiers": [{"column": "age", "type": "integer"}],
  "identifiers": [
    {
      "column": "order_token",
      "form": "KEYED_TOKEN",
      "tokenizer": "order_vault",
      "key_custodian": "secops",
      "attested_by": "steward",
      "attested_at": "2026-10-16T12:00:00Z",
      "format": {"regex": "^ORD-[0-9]{9}$"},
      "raw_patterns": ["email", "phone", "card"]
    }
  ],
  "operational_columns": [],
  "sensitive_columns": []
}"#;
        let policy = crate::parse_and_validate_policy(policy_json).unwrap();
        let verifier = IdentifierVerifier::compile(&policy).unwrap();

        let schema = Arc::new(Schema::new(vec![
            Field::new("age", DataType::Int32, true),
            Field::new("order_token", DataType::Utf8, true),
        ]));

        // Contains a 9-digit number that would match SSN if SSN were active, but ssn is excluded!
        let batch = RecordBatch::try_new(
            schema,
            vec![
                Arc::new(Int32Array::from(vec![30])) as ArrayRef,
                Arc::new(StringArray::from(vec![Some("ORD-123456789")])) as ArrayRef,
            ],
        )
        .unwrap();

        let res = verifier.verify_batch(&batch, true);
        assert!(res.is_ok());
    }
}

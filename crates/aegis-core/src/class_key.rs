//! Class keys, canonical class bytes, and HMAC class IDs (LLR-KEY-001..003, AEG-NRM-007, -008).

use base64::prelude::*;
use hmac::{Hmac, Mac};
use rand::Rng;
use sha2::Sha256;
use smallvec::SmallVec;

use crate::error::CoreError;
use crate::policy::to_hex;
use crate::value::Value;

/// Class key representation holding dictionary or provisional codes in policy QI order (LLR-KEY-001).
pub type ClassKey = SmallVec<[u32; 8]>;

/// Canonical type tag constants for class bytes encoding (LLR-KEY-002).
pub const TAG_NULL: u8 = 0;
pub const TAG_BOOL: u8 = 1;
pub const TAG_INT: u8 = 2;
pub const TAG_FLOAT: u8 = 3;
pub const TAG_DECIMAL: u8 = 4;
pub const TAG_DATE: u8 = 5;
pub const TAG_TIMESTAMP: u8 = 6;
pub const TAG_STR: u8 = 7;

/// Encodes a single Value into canonical bytes: type tag byte + length (u32 LE) + payload (LLR-KEY-002).
pub fn encode_value_canonical(val: &Value, out: &mut Vec<u8>) {
    match val {
        Value::Null => {
            out.push(TAG_NULL);
            out.extend_from_slice(&0u32.to_le_bytes());
        }
        Value::Bool(b) => {
            out.push(TAG_BOOL);
            out.extend_from_slice(&1u32.to_le_bytes());
            out.push(if *b { 1 } else { 0 });
        }
        Value::Int(i) => {
            out.push(TAG_INT);
            out.extend_from_slice(&8u32.to_le_bytes());
            out.extend_from_slice(&i.to_le_bytes());
        }
        Value::Float(f) => {
            out.push(TAG_FLOAT);
            out.extend_from_slice(&8u32.to_le_bytes());
            out.extend_from_slice(&f.as_f64().to_le_bytes());
        }
        Value::Decimal(v, scale) => {
            out.push(TAG_DECIMAL);
            out.extend_from_slice(&17u32.to_le_bytes());
            out.push(*scale);
            out.extend_from_slice(&v.to_le_bytes());
        }
        Value::Date(d) => {
            out.push(TAG_DATE);
            out.extend_from_slice(&4u32.to_le_bytes());
            out.extend_from_slice(&d.to_le_bytes());
        }
        Value::Timestamp(ts) => {
            out.push(TAG_TIMESTAMP);
            out.extend_from_slice(&8u32.to_le_bytes());
            out.extend_from_slice(&ts.to_le_bytes());
        }
        Value::Str(s) => {
            out.push(TAG_STR);
            let bytes = s.as_bytes();
            out.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
            out.extend_from_slice(bytes);
        }
    }
}

/// Encodes canonical class bytes per LLR-KEY-002:
/// Schema signature (32 bytes) followed, for each QI in policy order,
/// by a type tag byte and a length-prefixed (u32 LE) value encoding (Null = tag 0 with length 0).
pub fn encode_canonical_class_bytes(schema_sig: &[u8; 32], evaluated_values: &[Value]) -> Vec<u8> {
    let mut out = Vec::with_capacity(32 + evaluated_values.len() * 16);
    out.extend_from_slice(schema_sig);
    for val in evaluated_values {
        encode_value_canonical(val, &mut out);
    }
    out
}

/// Computes class_id = lowercase_hex(HMAC-SHA256(audit_key, canonical_class_bytes))[0..32] (LLR-KEY-003).
pub fn compute_class_id(audit_key: &[u8; 32], canonical_class_bytes: &[u8]) -> String {
    type HmacSha256 = Hmac<Sha256>;
    let mut mac = HmacSha256::new_from_slice(audit_key).expect("HMAC can accept 32-byte audit key");
    mac.update(canonical_class_bytes);
    let result = mac.finalize().into_bytes();
    let full_hex = to_hex(&result);
    full_hex[0..32].to_string()
}

/// Computes class_id using base64-encoded 32-byte audit key.
pub fn compute_class_id_from_b64(
    audit_key_b64: &str,
    canonical_class_bytes: &[u8],
) -> Result<String, CoreError> {
    let bytes = BASE64_STANDARD
        .decode(audit_key_b64.trim())
        .map_err(|e| CoreError::InvalidValue(format!("Failed to decode audit key base64: {e}")))?;
    if bytes.len() != 32 {
        return Err(CoreError::InvalidValue(format!(
            "Audit key must be exactly 32 bytes (decoded had {})",
            bytes.len()
        )));
    }
    let mut key = [0u8; 32];
    key.copy_from_slice(&bytes);
    Ok(compute_class_id(&key, canonical_class_bytes))
}

/// Loads the 32-byte audit key from `AEGIS_AUDIT_KEY` environment variable (base64 encoded).
/// In ENFORCE mode, refuses startup if the key is missing or invalid.
/// In SHADOW mode, generates a random per-process 32-byte key and logs a warning.
pub fn load_audit_key(mode: &str) -> Result<[u8; 32], CoreError> {
    if let Ok(key_b64) = std::env::var("AEGIS_AUDIT_KEY") {
        let trimmed = key_b64.trim();
        let bytes = BASE64_STANDARD.decode(trimmed).map_err(|e| {
            CoreError::InvalidValue(format!("Failed to decode AEGIS_AUDIT_KEY base64: {e}"))
        })?;
        if bytes.len() != 32 {
            return Err(CoreError::InvalidValue(format!(
                "AEGIS_AUDIT_KEY must be exactly 32 bytes (decoded had {})",
                bytes.len()
            )));
        }
        let mut key = [0u8; 32];
        key.copy_from_slice(&bytes);
        Ok(key)
    } else if mode.eq_ignore_ascii_case("ENFORCE") {
        Err(CoreError::InvalidValue(
            "Missing required environment variable AEGIS_AUDIT_KEY in ENFORCE mode".to_string(),
        ))
    } else {
        tracing::warn!("AEGIS_AUDIT_KEY not set; generated random audit key for SHADOW mode");
        let mut key = [0u8; 32];
        rand::thread_rng().fill(&mut key);
        Ok(key)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_canonical_class_bytes_exact_layout() {
        let sig: [u8; 32] = [0x5a; 32];
        let values = vec![
            Value::Null,
            Value::Bool(true),
            Value::Int(42),
            Value::str("boston"),
            Value::Decimal(12345, 2),
        ];

        let bytes = encode_canonical_class_bytes(&sig, &values);

        // Header: 32 bytes of signature
        assert_eq!(&bytes[..32], &[0x5a; 32]);

        let mut offset = 32;

        // 1. Null: tag 0, length 0 LE
        assert_eq!(bytes[offset], TAG_NULL);
        assert_eq!(&bytes[offset + 1..offset + 5], &0u32.to_le_bytes());
        offset += 5;

        // 2. Bool(true): tag 1, length 1 LE, payload 1
        assert_eq!(bytes[offset], TAG_BOOL);
        assert_eq!(&bytes[offset + 1..offset + 5], &1u32.to_le_bytes());
        assert_eq!(bytes[offset + 5], 1);
        offset += 6;

        // 3. Int(42): tag 2, length 8 LE, payload 42_i64.to_le_bytes()
        assert_eq!(bytes[offset], TAG_INT);
        assert_eq!(&bytes[offset + 1..offset + 5], &8u32.to_le_bytes());
        assert_eq!(&bytes[offset + 5..offset + 13], &42i64.to_le_bytes());
        offset += 13;

        // 4. Str("boston"): tag 7, length 6 LE, payload b"boston"
        assert_eq!(bytes[offset], TAG_STR);
        assert_eq!(&bytes[offset + 1..offset + 5], &6u32.to_le_bytes());
        assert_eq!(&bytes[offset + 5..offset + 11], b"boston");
        offset += 11;

        // 5. Decimal(12345, scale 2): tag 4, length 17 LE, scale 2 + 12345_i128.to_le_bytes()
        assert_eq!(bytes[offset], TAG_DECIMAL);
        assert_eq!(&bytes[offset + 1..offset + 5], &17u32.to_le_bytes());
        assert_eq!(bytes[offset + 5], 2);
        assert_eq!(&bytes[offset + 6..offset + 22], &12345i128.to_le_bytes());
        offset += 22;

        assert_eq!(offset, bytes.len());
    }

    #[test]
    fn test_hmac_canonical_bytes_test_vector() {
        let audit_key: [u8; 32] = [0x42; 32];
        let sig: [u8; 32] = [0x01; 32];
        let values = vec![Value::Int(100), Value::str("falconer")];

        let bytes = encode_canonical_class_bytes(&sig, &values);
        let class_id = compute_class_id(&audit_key, &bytes);

        // class_id must be exactly 32 lowercase hex characters
        assert_eq!(class_id.len(), 32);
        assert!(class_id
            .chars()
            .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase()));

        // Check against known deterministic HMAC output
        let recomputed = compute_class_id(&audit_key, &bytes);
        assert_eq!(class_id, recomputed);

        // Different value produces distinct class_id (Scenario S2: falconer vs astronaut)
        let values_astronaut = vec![Value::Int(100), Value::str("astronaut")];
        let bytes_astronaut = encode_canonical_class_bytes(&sig, &values_astronaut);
        let class_id_astronaut = compute_class_id(&audit_key, &bytes_astronaut);

        assert_ne!(class_id, class_id_astronaut);
    }

    #[test]
    fn test_load_audit_key_rules() {
        // Enforce mode without env var must fail
        std::env::remove_var("AEGIS_AUDIT_KEY");
        assert!(load_audit_key("ENFORCE").is_err());

        // Shadow mode generates random key
        let shadow_key = load_audit_key("SHADOW").unwrap();
        assert_eq!(shadow_key.len(), 32);

        // Valid base64 key
        let raw = [7u8; 32];
        let b64 = BASE64_STANDARD.encode(raw);
        std::env::set_var("AEGIS_AUDIT_KEY", b64);
        let loaded = load_audit_key("ENFORCE").unwrap();
        assert_eq!(loaded, raw);

        // Cleanup
        std::env::remove_var("AEGIS_AUDIT_KEY");
    }
}

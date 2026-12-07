//! Encrypted Raw-QI Vault for quarantine records (`_aegis_raw_vault`).
//!
//! Uses AES-256-GCM with time-windowed Data Encryption Keys (Window DEKs) derived via
//! HMAC-SHA256 HKDF from `AEGIS_VAULT_KEY`, 256-byte block padding to prevent length
//! side-channels, and row-bound Additional Authenticated Data (AAD) to block ciphertext
//! transplant attacks.

use std::collections::{BTreeMap, HashSet};

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::Engine as _;
use hmac::{Hmac, Mac};
use rand::RngCore;
use sha2::Sha256;

use crate::error::CoreError;
use crate::value::Value;

type HmacSha256 = Hmac<Sha256>;

/// Magic bytes prefixing every decrypted/binary vault envelope.
pub const VAULT_MAGIC: &[u8; 8] = b"AEGISVLT";
/// Binary envelope format version.
pub const VAULT_FORMAT_VERSION: u8 = 1;
/// Fixed block size in bytes for padded plaintext payloads (length side-channel mitigation).
pub const VAULT_PAD_BLOCK_BYTES: usize = 256;

/// Runtime vault encryption context attached to an evaluation pass.
#[derive(Clone, Debug)]
pub struct VaultContext<'a> {
    pub master_key: &'a [u8; 32],
    pub key_id: &'a str,
    pub window_hours: u32,
    pub table_name: &'a str,
    pub schema_sig_hex: &'a str,
}

/// Computes the discrete key-rotation window identifier for a given Unix timestamp (seconds).
#[inline]
pub fn current_window_id(unix_secs: u64, window_hours: u32) -> u64 {
    let window_secs = (window_hours.max(1) as u64) * 3600;
    unix_secs / window_secs
}

/// Derives a 256-bit Window DEK from the master `AEGIS_VAULT_KEY` using HKDF-Extract/Expand
/// over `(key_id, window_id)`.
pub fn derive_window_dek(master_key: &[u8; 32], key_id: &str, window_id: u64) -> [u8; 32] {
    // HKDF-Extract with domain salt
    let mut extract =
        <HmacSha256 as Mac>::new_from_slice(b"aegis-vault-hkdf-salt-v1").expect("valid key len");
    extract.update(master_key);
    let prk = extract.finalize().into_bytes();

    // HKDF-Expand (single 32-byte block, counter = 0x01)
    let mut expand = <HmacSha256 as Mac>::new_from_slice(&prk).expect("valid key len");
    expand.update(b"AEGIS-RAW-VAULT-DEK-V1|");
    expand.update(key_id.as_bytes());
    expand.update(b"|");
    expand.update(&window_id.to_le_bytes());
    expand.update(&[0x01]);
    let okm = expand.finalize().into_bytes();

    let mut dek = [0u8; 32];
    dek.copy_from_slice(&okm[..32]);
    dek
}

/// Builds row-bound Additional Authenticated Data (AAD) binding ciphertext to a table,
/// row ID, and policy schema signature.
pub fn build_vault_aad(table_name: &str, row_id: &str, schema_sig_hex: &str) -> Vec<u8> {
    let mut aad = Vec::with_capacity(table_name.len() + row_id.len() + schema_sig_hex.len() + 2);
    aad.extend_from_slice(table_name.as_bytes());
    aad.push(0);
    aad.extend_from_slice(row_id.as_bytes());
    aad.push(0);
    aad.extend_from_slice(schema_sig_hex.as_bytes());
    aad
}

/// Serializes normalized QI values into a fixed 256-byte-multiple padded buffer.
pub fn pad_vault_payload(values: &[Value]) -> Result<Vec<u8>, CoreError> {
    let serialized = bincode::serialize(values)
        .map_err(|e| CoreError::SpoolCrypto(format!("Failed to serialize vault QIs: {e}")))?;
    let total_needed = 4usize
        .checked_add(serialized.len())
        .ok_or_else(|| CoreError::SpoolCrypto("Vault payload overflow".to_string()))?;
    let padded_len = total_needed.div_ceil(VAULT_PAD_BLOCK_BYTES).max(1) * VAULT_PAD_BLOCK_BYTES;
    let mut buf = vec![0u8; padded_len];
    let len_u32 = u32::try_from(serialized.len())
        .map_err(|_| CoreError::SpoolCrypto("Vault payload exceeds u32 max".to_string()))?;
    buf[0..4].copy_from_slice(&len_u32.to_le_bytes());
    buf[4..4 + serialized.len()].copy_from_slice(&serialized);
    Ok(buf)
}

/// Unpads a decrypted 256-byte-aligned vault buffer and deserializes the normalized QI tuple.
pub fn unpad_vault_payload(padded: &[u8]) -> Result<Vec<Value>, CoreError> {
    if padded.len() < 4 || !padded.len().is_multiple_of(VAULT_PAD_BLOCK_BYTES) {
        return Err(CoreError::SpoolCrypto(
            "Invalid padded vault payload length".to_string(),
        ));
    }
    let len = u32::from_le_bytes([padded[0], padded[1], padded[2], padded[3]]) as usize;
    if 4 + len > padded.len() {
        return Err(CoreError::SpoolCrypto(
            "Corrupt vault payload length prefix".to_string(),
        ));
    }
    bincode::deserialize(&padded[4..4 + len])
        .map_err(|e| CoreError::SpoolCrypto(format!("Vault payload decode failed: {e}")))
}

/// Encrypts a row's normalized pre-generalized QI values into a base64 vault envelope.
pub fn encrypt_vault_entry(
    values: &[Value],
    ctx: &VaultContext<'_>,
    row_id: &str,
    unix_secs: u64,
) -> Result<String, CoreError> {
    let key_id_bytes = ctx.key_id.as_bytes();
    if key_id_bytes.is_empty() || key_id_bytes.len() > u8::MAX as usize {
        return Err(CoreError::SpoolCrypto(
            "vault key_id must be 1..=255 bytes".to_string(),
        ));
    }
    let window_id = current_window_id(unix_secs, ctx.window_hours);
    let dek = derive_window_dek(ctx.master_key, ctx.key_id, window_id);

    let padded = pad_vault_payload(values)?;
    let aad = build_vault_aad(ctx.table_name, row_id, ctx.schema_sig_hex);

    let mut nonce_bytes = [0u8; 12];
    rand::thread_rng().fill_bytes(&mut nonce_bytes);

    let cipher = Aes256Gcm::new_from_slice(&dek)
        .map_err(|e| CoreError::SpoolCrypto(format!("Vault cipher init failed: {e}")))?;
    let nonce = Nonce::from_slice(&nonce_bytes);
    let ciphertext = cipher
        .encrypt(
            nonce,
            Payload {
                msg: &padded,
                aad: &aad,
            },
        )
        .map_err(|e| CoreError::SpoolCrypto(format!("Vault encryption failed: {e}")))?;

    let mut frame = Vec::with_capacity(8 + 1 + 1 + key_id_bytes.len() + 8 + 12 + ciphertext.len());
    frame.extend_from_slice(VAULT_MAGIC);
    frame.push(VAULT_FORMAT_VERSION);
    frame.push(key_id_bytes.len() as u8);
    frame.extend_from_slice(key_id_bytes);
    frame.extend_from_slice(&window_id.to_le_bytes());
    frame.extend_from_slice(&nonce_bytes);
    frame.extend_from_slice(&ciphertext);

    Ok(base64::engine::general_purpose::STANDARD.encode(frame))
}

/// Decrypts a base64-encoded `_aegis_raw_vault` envelope using the provided keyring, checking
/// revoked Window DEKs and verifying row-bound AAD.
pub fn decrypt_vault_entry(
    encoded: &str,
    keyring: &BTreeMap<String, [u8; 32]>,
    revoked_windows: &HashSet<u64>,
    table_name: &str,
    row_id: &str,
    schema_sig_hex: &str,
) -> Result<Vec<Value>, CoreError> {
    let raw = base64::engine::general_purpose::STANDARD
        .decode(encoded.trim())
        .map_err(|e| CoreError::SpoolCrypto(format!("Vault base64 decode failed: {e}")))?;

    // Minimum size: magic(8) + ver(1) + kid_len(1) + kid(>=1) + win(8) + nonce(12) + tag(16)
    if raw.len() < 8 + 1 + 1 + 1 + 8 + 12 + 16 {
        return Err(CoreError::SpoolCrypto(
            "Vault envelope truncated".to_string(),
        ));
    }
    if &raw[0..8] != VAULT_MAGIC {
        return Err(CoreError::SpoolCrypto("Vault magic mismatch".to_string()));
    }
    if raw[8] != VAULT_FORMAT_VERSION {
        return Err(CoreError::SpoolCrypto(format!(
            "Unsupported vault envelope version {}",
            raw[8]
        )));
    }
    let kid_len = raw[9] as usize;
    let header_end = 10 + kid_len + 8 + 12;
    if kid_len == 0 || raw.len() < header_end + 16 {
        return Err(CoreError::SpoolCrypto(
            "Invalid vault key_id length or truncated ciphertext".to_string(),
        ));
    }

    let key_id = std::str::from_utf8(&raw[10..10 + kid_len])
        .map_err(|_| CoreError::SpoolCrypto("Invalid UTF-8 in vault key_id".to_string()))?;
    let win_start = 10 + kid_len;
    let window_id = u64::from_le_bytes([
        raw[win_start],
        raw[win_start + 1],
        raw[win_start + 2],
        raw[win_start + 3],
        raw[win_start + 4],
        raw[win_start + 5],
        raw[win_start + 6],
        raw[win_start + 7],
    ]);
    if revoked_windows.contains(&window_id) {
        return Err(CoreError::SpoolCrypto(format!(
            "Vault window DEK {window_id} has been cryptographically shredded"
        )));
    }

    let master_key = keyring.get(key_id).ok_or_else(|| CoreError::KeyMissing {
        name: format!("AEGIS_VAULT_KEY[{key_id}]"),
    })?;

    let nonce_start = win_start + 8;
    let nonce = Nonce::from_slice(&raw[nonce_start..nonce_start + 12]);
    let ciphertext = &raw[header_end..];

    let dek = derive_window_dek(master_key, key_id, window_id);
    let aad = build_vault_aad(table_name, row_id, schema_sig_hex);

    let cipher = Aes256Gcm::new_from_slice(&dek)
        .map_err(|e| CoreError::SpoolCrypto(format!("Vault cipher init failed: {e}")))?;
    let padded = cipher
        .decrypt(
            nonce,
            Payload {
                msg: ciphertext,
                aad: &aad,
            },
        )
        .map_err(|e| {
            CoreError::SpoolCrypto(format!("Vault decryption/AAD verification failed: {e}"))
        })?;

    unpad_vault_payload(&padded)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_vault_roundtrip_padding_and_aad() {
        let key = [0x42u8; 32];
        let ctx = VaultContext {
            master_key: &key,
            key_id: "k1",
            window_hours: 24,
            table_name: "patient_telemetry",
            schema_sig_hex: "deadbeef",
        };
        let short_vals = vec![Value::int(88), Value::str("02138"), Value::str("Clerk")];
        let long_vals = vec![
            Value::int(88),
            Value::str("02138"),
            Value::str("Senior Pediatric Cardiovascular Neuro-Oncologist Retired"),
        ];

        let enc_short = encrypt_vault_entry(&short_vals, &ctx, "b1:0", 1_700_000_000).unwrap();
        let enc_long = encrypt_vault_entry(&long_vals, &ctx, "b1:1", 1_700_000_000).unwrap();

        // Both fit inside a single 256-byte padded block -> identical encoded ciphertext length!
        assert_eq!(enc_short.len(), enc_long.len());

        let mut keyring = BTreeMap::new();
        keyring.insert("k1".to_string(), key);
        let revoked = HashSet::new();

        let dec_short = decrypt_vault_entry(
            &enc_short,
            &keyring,
            &revoked,
            "patient_telemetry",
            "b1:0",
            "deadbeef",
        )
        .unwrap();
        assert_eq!(dec_short, short_vals);

        // Wrong row_id (transplant attack) MUST fail AAD verification
        assert!(decrypt_vault_entry(
            &enc_short,
            &keyring,
            &revoked,
            "patient_telemetry",
            "b1:1",
            "deadbeef"
        )
        .is_err());

        // Wrong table MUST fail AAD verification
        assert!(decrypt_vault_entry(
            &enc_short,
            &keyring,
            &revoked,
            "other_table",
            "b1:0",
            "deadbeef"
        )
        .is_err());

        // Revoked Window DEK MUST fail cryptographic shredding check
        let win_id = current_window_id(1_700_000_000, 24);
        let mut revoked_with_win = HashSet::new();
        revoked_with_win.insert(win_id);
        assert!(decrypt_vault_entry(
            &enc_short,
            &keyring,
            &revoked_with_win,
            "patient_telemetry",
            "b1:0",
            "deadbeef"
        )
        .is_err());
    }
}

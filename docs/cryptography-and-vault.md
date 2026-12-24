# Cryptography & Encrypted Raw-QI Vault (`_aegis_raw_vault`)

Aegis v0.3.0 introduces an opt-in **Encrypted Raw-QI Vault** (`quarantine.encrypted_raw_vault: true`) enabling compliant boundary-shift remediation of quarantined records without exposing plaintext quasi-identifiers in long-lived quarantine storage or weakening release-time shredding guarantees.

## 1. Key Hierarchy

| Key Name | Environment Variable | Purpose | Storage Boundary |
| :--- | :--- | :--- | :--- |
| Audit HMAC Key | `AEGIS_AUDIT_KEY` (or persisted `state_dir/keys/audit.key`) | Deterministic `_aegis_class_id`, quarantine Merkle leaves, and epoch-scoped `ENTITY` pseudonymization. | Data-plane VPC / trusted gate process |
| Spool Encryption Key | `AEGIS_SPOOL_KEY` | Protects emergency failover `.aegisspool` batches (AES-256-GCM). | Data-plane VPC |
| Vault Master Key | `AEGIS_VAULT_KEY` / `AEGIS_VAULT_KEYRING` | Root Key-Encryption-Key (KEK) deriving time-windowed Data Encryption Keys (DEKs). | Customer KMS / VPC only (never exported to external control planes) |
| Ledger Signing Key | `AEGIS_LEDGER_SIGNING_KEY` | Ed25519 signature chain over decisions, retractions, releases, and policy migrations. | Data-plane host with optional `AEGIS_LEDGER_PUBLIC_KEY_PIN` |

### Key Enforcement Rules
- Setting `enforcement.require_persistent_audit_key: true` (or `AEGIS_STRICT_KEYS=1`) requires `AEGIS_AUDIT_KEY` to be explicitly provided in `ENFORCE` mode (`AEG-CFG-003`), preventing accidental ephemeral key generation across restarts.
- When `quarantine.encrypted_raw_vault: true` is enabled in `ENFORCE` mode, `AEGIS_VAULT_KEY` (32 bytes base64 or hex) is mandatory at gate startup.

## 2. Wire Envelope & Cryptographic Construction

Each quarantined row gets an optional nullable UTF-8 column `_aegis_raw_vault` encoded as base64 of the canonical binary envelope:

```text
magic ("AEGISVLT", 8B)
|| format_version (uint8 = 1)
|| key_id_len (uint16 LE)
|| key_id_utf8 (key_id_len bytes)
|| window_id (uint64 LE = unix_seconds / (vault_window_hours * 3600))
|| nonce (12B CSPRNG)
|| aes_256_gcm_ciphertext_and_tag
```

### Window-DEK Derivation (HKDF-SHA256)
For each vault key `master_key` (`key_id`) and epoch window `window_id`, Aegis derives a dedicated 256-bit window key:

```text
DEK = HKDF-SHA256(
    ikm = master_key,
    salt = "aegis-vault-dek-v1",
    info = "kid=" || key_id || "|window=" || window_id_decimal
)
```

### Fixed-Block Padding & Row-Bound AAD
1. **Length-Hiding Padding:** The serialized raw QI payload (`table`, `row_id`, canonical normalized values) is prefixed with a 4-byte little-endian length, padded with random bytes to the next multiple of **256 bytes**, preventing ciphertext length from leaking occupation or category strings.
2. **Associated Authenticated Data (AAD):** AES-256-GCM binds:
   `table_name || 0x00 || _aegis_row_id || 0x00 || schema_signature || 0x00 || key_id || 0x00 || window_id`
   Swapping or transplanting `_aegis_raw_vault` between rows or tables deterministically fails tag verification.

## 3. Atomic & Window Crypto-Shredding

- **Shred-on-Release:** When `Reconciler` or `migrate_policy()` promotes quarantined rows to the protected table, `_aegis_raw_vault` is set to `NULL` (`None`) atomically in the storage adapter transaction across `MemoryAdapter`, `DuckDBAdapter`, and `DeltaAdapter`.
- **Snapshot & Lakehouse Immunity:** Passing expired `revoked_windows` to `decrypt_quarantine_vault` or rotating out a window DEK renders old historical lakehouse files (Parquet/Delta time-travel snapshots prior to `VACUUM`) cryptographically undecryptable.

## 4. Cloud KMS & HashiCorp Vault Envelope Key Wrapping

Production deployments can store KMS-wrapped envelope URIs in `AEGIS_VAULT_KEY`, `AEGIS_VAULT_KEYRING`, `AEGIS_SPOOL_KEY`, or `AEGIS_AUDIT_KEY` instead of raw base64/hex key material:

```text
<scheme>:v1:<key_id>:<base64_ciphertext>
```

| Provider Class (`aegis.kms`) | Scheme | Optional Extra | Env Config |
| :--- | :--- | :--- | :--- |
| `AwsKmsEnvelopeProvider` | `awskms` | `aegis-privacy-gate[aws]` | `AEGIS_KMS_PROVIDER=aws`, `AEGIS_AWS_KMS_KEY_ID` |
| `GcpKmsEnvelopeProvider` | `gcpkms` | `aegis-privacy-gate[gcp]` | `AEGIS_KMS_PROVIDER=gcp`, `AEGIS_GCP_KMS_KEY_NAME` |
| `HashiCorpVaultTransitProvider` | `hcvault` | *(stdlib only)* | `AEGIS_KMS_PROVIDER=vault`, `AEGIS_VAULT_ADDR`, `AEGIS_VAULT_TRANSIT_KEY`, `AEGIS_VAULT_TOKEN` |

All three providers bind `key_id` as authenticated encryption context (`EncryptionContext` / AAD / Transit `context`), so transplanting a wrapped ciphertext across key IDs fails decryption deterministically.

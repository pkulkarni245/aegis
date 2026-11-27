# ADR-0004: Opt-In Encrypted Raw-QI Vault with Window-DEK Shredding

- **Status:** Accepted (Aegis v0.3.0)
- **Context:** Standard Aegis quarantine stores only generalized quasi-identifiers, preserving strict minimization. However, when outliers require a boundary shift (e.g., shifting age bins from `[80-90]` to `[85-90]`) rather than a pure coarsening, generalized values alone cannot reconstruct exact bin membership. Conversely, storing plaintext raw QIs undermines quarantine minimization and creates copy-on-write lakehouse deletion gaps (Delta/Parquet snapshots retaining old row groups until `VACUUM`).
- **Decision:** Introduce an opt-in, AES-256-GCM **Encrypted Raw-QI Vault** (`_aegis_raw_vault`) disabled by default (`quarantine.encrypted_raw_vault: false`):
  1. Only quarantined rows are encrypted (zero overhead on admitted fast path).
  2. Keys derive per time window via `HKDF-SHA256(AEGIS_VAULT_KEY, window_id)` so revoking a window DEK cryptographically shreds historical lakehouse snapshots immediately.
  3. Plaintexts are padded to 256-byte boundaries to prevent category-length leakage, with row/table/schema AAD binding (`table\0row_id\0schema_sig`).
  4. Releasing or purging a row atomically writes `_aegis_raw_vault = NULL`.
- **Consequences:** Zero plaintext raw QIs persist in quarantine tables; background `Reconciler` never needs `AEGIS_VAULT_KEY` because standard generalized QI columns remain alongside `_aegis_raw_vault`.

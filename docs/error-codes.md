# Error Codes & Operator Remediation Catalog

| Code Pattern | Exception Class | Root Cause | Operator Remediation |
| :--- | :--- | :--- | :--- |
| `AEG-CFG-001` | `PolicyValidationError` | Policy YAML/JSON failed Draft 2020-12 schema or Rust semantic validation. | Run `aegis policy validate <file>` and inspect reported field paths. |
| `AEG-CFG-002` | `ConfigurationError` (Missing Key) | `AEGIS_SPOOL_KEY` or `AEGIS_VAULT_KEY` omitted in `ENFORCE` mode. | Provision 32-byte base64/hex secrets via KMS/env before calling `AegisGate.open()`. |
| `AEG-CFG-003` | `ConfigurationError` (Audit Key / Ledger Pin) | `require_persistent_audit_key: true` without `AEGIS_AUDIT_KEY`, or ledger public key mismatch against `AEGIS_LEDGER_PUBLIC_KEY_PIN`. | Restore original `AEGIS_AUDIT_KEY` or `AEGIS_LEDGER_SIGNING_KEY`; never overwrite an existing ledger public key file. |
| `AEG-CON-001` | `CommitConflictError` | Concurrent writer advanced storage watermark between evaluation and commit. | Automatic 4-attempt change-feed hydration & retry in `AegisGate.admit()`; check `aegis_batches_refused_total` if exhausted. |
| `AEG-CON-002` | `StalePolicyEpochError` | Sibling writer/replica committed against a superseded `policy_hash` after migration or epoch cutover. | Automatically triggers `reload_policy()` and batch re-evaluation; verify shared `state_dir/active_policy.json` permissions. |
| `AEG-FLT-001` | `SpoolFullError` | Emergency spool directory exceeded configured `spool.max_bytes`. | Free disk or drain backlog via `aegis spool drain --policy <file>`. |
| `AEG-SPL-002` | `CommitFailedError` | Non-recoverable commit error or retry exhaustion in `SHADOW` mode. | Inspect underlying storage adapter logs and `state_dir/spool`. |
| `AEG-SNP-001` | `SnapshotPolicyMismatchError` / `SnapshotCorruptError` | `.aegissnap` policy hash mismatch or CRC/GCM authentication failure. | `AegisGate.open()` automatically falls back to storage rebuild from protected table snapshot. |
| `AEG-PRO-001` | `ProfilerError` | SQL execution or schema error during quarantine-rate estimation (`estimate_quarantine_rate`). | Verify source table schema/permissions; Aegis fails closed instead of substituting `0.0`. |
| `AEG-QUA-BELOW_L` | Quarantined Row Reason `BELOW_L` | Class size meets $k$, but sensitive-column Shannon entropy fails $\exp(H(S)) \ge \ell$. | Wait for diverse arrivals, relax `l_diversity.min_l`, or switch `l_diversity.mode` to `WARN`. |

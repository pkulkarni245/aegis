# Aegis Operational Architecture and Operations Guide

This document defines operational procedures, key management protocols, emergency spool handling, snapshot administration, and the mandatory Caller Contract for Aegis per Section 3, Section 5, and Section 9 of the Aegis Specification.

---

## 1. The Caller Contract (I4 / AEG-FLT-004)

The core privacy invariant of Aegis is that no row reaches the protected table without a computed and committed verdict. Because operating system-level process terminations (such as Linux Out-Of-Memory / OOM kills) cannot be caught or handled in-process, client applications must adhere to the following strict contract:

1. **Failure Means Not Admitted**:
   Any exception, timeout, network error, or process crash during `AegisGate.admit()` means the batch has **not** been admitted to the protected table.
2. **Never Write Externally**:
   The caller **MUST NOT** bypass the gate or write the batch to the protected table by any external means (direct SQL, ETL scripts, bypass pipelines).
3. **Idempotent Retry**:
   If a client pipeline encounters an error or crash, it must resubmit the batch through `AegisGate.admit()` using the **identical `batch_id`**. The storage adapter's batch ledger guarantees idempotency: already-committed batches return success without duplicating rows in the protected table or double-counting counts in the engine's privacy indices.
4. **Emergency Spool as Safety Net**:
   When transient storage commit failures, memory pressure, or index inconsistencies occur, Aegis spools the batch to durable encrypted storage. Once resolved, batches are replayed via `aegis spool drain`.

---

## 2. Key Management (AEG-FLT-002, LLR-SPL-002, AEG-AUD-002)

Aegis relies on cryptographic keys for emergency spool encryption and audit logging.

### 2.1 Spool Key (`AEGIS_SPOOL_KEY`)
- **Algorithm**: AES-256-GCM.
- **Length**: Exactly 32 bytes (256 bits), supplied as standard base64 or lowercase hex.
- **Key ID**: Configured via `AEGIS_SPOOL_KEY_ID` (defaults to `"default"`).
- **Enforcement Requirement**:
  - In `ENFORCE` mode, Aegis **refuses to start** if `AEGIS_SPOOL_KEY` is not provided.
  - In `SHADOW` mode, spooling is never performed and the spool key is optional.
- **Nonce Protocol**: Each spooled file generates 12 cryptographically secure pseudo-random bytes (`OsRng`) stored in the file header. Nonces are never reused.

### 2.2 Audit Key (`AEGIS_AUDIT_KEY`)
- **Algorithm**: HMAC-SHA256 for blinded class IDs in audit trails.
- **Length**: Exactly 32 bytes, supplied as standard base64 or hex.
- **Key ID**: Configured via `AEGIS_AUDIT_KEY_ID`.
- **Default**: If omitted in non-production environments, an ephemeral 32-byte key is generated at startup.

---

## 3. Emergency Spool Architecture (AEG-FLT-002..005)

### 3.1 Durability and Ephemeral Storage Warnings (LLR-SPL-004)
The emergency spool directory (`spool_dir`) MUST be placed on non-ephemeral, durable persistent storage (e.g. persistent NVMe, EBS, or SAN volumes).
At startup, Aegis inspects the spool directory path and `/proc/mounts`. If the spool directory is located under `/tmp`, `/var/tmp`, or resides on a `tmpfs` mount, Aegis raises an explicit `UserWarning` indicating that spool durability is at risk.

### 3.2 File Format (Section 12.2)
Each spooled file is stored in `<spool_dir>/<table>/<sequence>-<batch_id>.aegisspool`:
- `offset 0..8`: Magic bytes `b"AEGISSPL"`.
- `offset 8..10`: Format version `u16 LE` (currently `1`).
- `offset 10..14`: Header length `u32 LE` ($H$).
- `offset 14..14+H`: UTF-8 JSON header containing `{batch_id, policy_hash, reason, created_at, rows, key_id, nonce}`.
- `offset 14+H..end`: AES-256-GCM ciphertext of the Arrow IPC stream, with Additional Authenticated Data (AAD) covering bytes `[0, 14+H)`.

Any tampering with header fields, ciphertext, nonce, or metadata causes AES-GCM authentication to fail and raises `SpoolError`.

### 3.3 Capacity Limits and Back-Pressure (AEG-FLT-005, LLR-SPL-003)
The emergency spool has a strict capacity limit defined by `limits.spool_max_mb` in the active policy (minimum 1 MB, default 4096 MB).
- Before creating a new spool file, Aegis calculates total spool bytes on disk.
- If adding the new file would exceed `spool_max_mb`, Aegis writes **nothing** and raises `SpoolFullError`.
- This applies back-pressure to ingestion pipelines. **Data is never dropped**.

### 3.4 Spool Drain Procedure (AEG-FLT-003, LLR-SPL-005)
Spooled files are drained and re-evaluated through the normal gate pipeline:
1. Scan `<spool_dir>/<table>/*.aegisspool` sorted in arrival order by sequence number.
2. Decrypt and deserialize each Arrow batch.
3. Submit through `AegisGate.admit(batch, batch_id=batch_id)`.
4. Upon successful commit, unlink the spool file and `fsync` the table spool directory.
5. If re-evaluation fails (or is spooled again due to continuing degraded mode), the file remains on disk.

---

## 4. Snapshot Administration and Recovery

### 4.1 Snapshot Mechanism
The in-memory Stage 2 prefix trie is periodically persisted to `<state_dir>/snapshots/` to enable rapid recovery without rescanning the historical baseline.
- **Triggers**: Configured via policy parameters:
  - `snapshot_interval_seconds`: Maximum wall-clock time between snapshots (default 300 seconds).
  - `snapshot_threshold_batches`: Maximum committed batches between snapshots (default 1000 batches).
- **Atomic Two-Phase Write**: Snapshots are written to a `.tmp` file and atomically renamed to `snapshot-<watermark>.aegissnap`.
- **Integrity Check**: Snapshots include a SHA-256 digest over the serialized trie. Corrupted or partially written snapshots are rejected on load.

### 4.2 Degraded Mode and Recovery Playbook
If no snapshot exists or the latest snapshot is corrupted:
1. Aegis enters **degraded mode** at startup.
2. The gate safely admits intra-batch short-circuit cohorts ($c \ge k$) and cohorts proven absent by Stage 1.
3. Cohorts requiring historical Stage 2 verification are spooled with reason `DEGRADED_MODE`.
4. In the background, the gate rebuilds Stage 2 from durable storage.
5. Once the rebuild completes, degraded mode is cleared, and `aegis spool drain` replays all spooled batches.

---

## 5. Operational CLI Playbook

Aegis provides a CLI suite (`aegis`) for daily operations:

### 5.1 Profile a Dataset
Analyze a baseline dataset to infer quasi-identifiers, recommend cliques for Stage 1, and draft a policy:
```bash
aegis profile --source parquet --path /data/clinical_encounters/ --output policy_draft.json
```

### 5.2 Initialize a Baseline
Load an existing historical table, build initial Stage 1 spatial bounds, and record the baseline watermark:
```bash
aegis init --policy policy.json --state-dir /var/lib/aegis/state
```

### 5.3 Inspect Gate State
Inspect active policy, watermark, memory usage, and quarantine size without modifying data:
```bash
aegis inspect --state-dir /var/lib/aegis/state --json
```

### 5.4 Drain Emergency Spool
Replay accumulated spooled batches following a resolved storage outage:
```bash
aegis spool drain --state-dir /var/lib/aegis/state --policy policy.json
```

### 5.5 Verify Index Consistency
Verify in-memory trie counts against underlying storage tables (scheduled maintenance):
```bash
aegis verify-index --policy policy.json --state-dir /var/lib/aegis/state
```

---

## 6. Observability and Alerting

Aegis exposes Prometheus metrics per `AEG-OBS-001`:

| Metric | Type | Alert Condition | Remediation |
| :--- | :--- | :--- | :--- |
| `aegis_spool_files` | Gauge | `> 0` for > 15 minutes | Check downstream storage health; run `aegis spool drain` |
| `aegis_spool_bytes` | Gauge | `> 80%` of `spool_max_mb` | Storage outage pending; apply upstream ingestion back-pressure |
| `aegis_foreign_writes_detected` | Counter | `> 0` | Unauthorized pipeline writing directly to table; enforce storage permissions |
| `aegis_degraded_mode_active` | Gauge | `== 1` for > 30 minutes | Snapshot rebuild stalled or storage scan slow; check disk I/O |
| `aegis_memory_pressure_events` | Counter | Rapidly increasing | Trie approaching `memory_limit_mb`; review generalization rules or increase RAM |

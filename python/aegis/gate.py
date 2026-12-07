"""AegisGate orchestration: admissions, recovery, degraded mode, and commits (Section 9.3)."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
import warnings
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import pyarrow as pa

import aegis
from aegis._core import Engine
from aegis.adapters.base import CommitResult, QuarantineFilter, StorageAdapter
from aegis.erosion import ErosionEvent
from aegis.exceptions import (
    CapabilityNotSupportedError,
    CommitConflictError,
    CommitFailedError,
    ConfigurationError,
    EnforcementPointError,
    EnforcementPointWarning,
    IndexInconsistencyError,
    SnapshotCorruptError,
    SnapshotError,
    SnapshotFormatError,
    SnapshotPolicyMismatchError,
    SpoolFullError,
    StalePolicyEpochError,
)
from aegis.hydrator import Hydrator
from aegis.keys import (
    load_or_create_persistent_audit_key,
    load_spool_key,
    load_vault_key,
)
from aegis.ledger import AuditLedger
from aegis.migration import (
    inspect_aggregates as _inspect_aggregates,
)
from aegis.migration import (
    migrate_policy as _migrate_policy,
)
from aegis.migration import (
    preserve_quarantine_timestamps,
    rekey_entity_column,
    write_active_policy_state,
)
from aegis.models import AdmissionResult, BatchVerdict
from aegis.policy import Policy
from aegis.reconciler import Reconciler, unpack_quarantined_table
from aegis.snapshotter import Snapshotter, decrypt_snapshot_bytes, is_snapshot_encrypted

logger = logging.getLogger("aegis")
_BATCH_ID_REGEX = re.compile(r"^[A-Za-z0-9._:#-]+$")


class AegisGate:
    """Orchestration gate managing evaluation, conflict resolution, and atomic commits."""

    def __init__(
        self,
        policy: Policy,
        adapter: StorageAdapter,
        state_dir: str | os.PathLike[str],
        *,
        spool_dir: str | os.PathLike[str] | None = None,
        spool_key: Optional[bytes] = None,
        audit_key: Optional[bytes] = None,
        snapshot_key: Optional[bytes] = None,
        vault_key: Optional[bytes] = None,
        vault_key_id: Optional[str] = None,
    ) -> None:
        self.policy = policy
        self.adapter = adapter
        self.state_dir = Path(state_dir)
        self.spool_dir = Path(spool_dir) if spool_dir is not None else (self.state_dir / "spool")
        self._spool_key = spool_key
        self._audit_key = audit_key
        self._vault_key = vault_key
        self._vault_key_id = vault_key_id
        self._resolved_spool_key: Optional[bytes] = None
        self._resolved_spool_key_id: str = "default"
        self._resolved_audit_key: Optional[bytes] = None
        self._resolved_audit_key_id: str = "default"
        self._resolved_vault_key: Optional[bytes] = None
        self._resolved_vault_key_id: str = "default"

        if snapshot_key is not None:
            self._snapshot_key: Optional[bytes] = snapshot_key
        elif os.environ.get("AEGIS_SNAPSHOT_KEY"):
            try:
                import base64

                self._snapshot_key = base64.b64decode(os.environ["AEGIS_SNAPSHOT_KEY"].strip())
            except Exception:
                self._snapshot_key = os.environ["AEGIS_SNAPSHOT_KEY"].encode("utf-8")[:32]
        else:
            self._snapshot_key = None

        self._commit_lock = threading.Lock()
        self._is_open = False
        self._snapshotter: Optional[Snapshotter] = None
        self._reconciler: Optional[Reconciler] = None
        self._hydrator: Optional[Hydrator] = None
        self._ledger: Optional[AuditLedger] = None
        self._rebuild_thread: Optional[threading.Thread] = None
        self._rebuild_pause_event: Optional[threading.Event] = None
        self.engine: Optional[Engine] = None

        # Erosion and foreign writes (AEG-DEL-003, AEG-ENF-003)
        self._erosion_events: list[ErosionEvent] = []
        self._foreign_writes_detected: int = 0
        self._failed_closed_classes: set[str] = set()

        # Metrics tracking (AEG-OBS-001)
        self._quarantined_by_reason: dict[str, int] = {}
        self._spooled_by_reason: dict[str, int] = {}
        self._batches_refused_by_error: dict[str, int] = {}
        self._reconciler_released_total: int = 0
        self._watermark_timestamp: float = time.time()

    def __enter__(self) -> AegisGate:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def open(self, *, async_rebuild: bool = False) -> None:
        """Open storage, recover from snapshot or baseline, load bounds, and start threads."""
        if self._is_open:
            return

        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.spool_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

        # Check ephemeral-path warning for spool_dir (LLR-SPL-004)
        spool_str = str(self.spool_dir.resolve())
        is_ephemeral = spool_str.startswith("/tmp") or spool_str.startswith("/var/tmp")
        if not is_ephemeral and os.path.exists("/proc/mounts"):
            try:
                with open("/proc/mounts", encoding="utf-8") as f:
                    for line in f:
                        parts = line.split()
                        if len(parts) >= 3 and parts[2] == "tmpfs":
                            if spool_str.startswith(parts[1]):
                                is_ephemeral = True
                                break
            except Exception:
                pass
        if is_ephemeral:
            warnings.warn(
                f"Spool directory '{self.spool_dir}' is on an ephemeral filesystem or under /tmp",
                UserWarning,
                stacklevel=2,
            )

        # 1. Connect adapter
        self.adapter.connect()

        # 2. Enforcement point check (AEG-ENF-001)
        if self.policy.mode == "ENFORCE":
            try:
                report = self.adapter.check_enforcement()
                if report.foreign_writers_detected:
                    strict = bool(
                        self.policy.raw.get("enforcement", {}).get("strict_enforcement", True)
                    )
                    if strict:
                        raise EnforcementPointError(
                            "Foreign writers detected on protected table in strict enforcement mode"
                        )
                    warnings.warn(
                        "Foreign writers detected on protected table",
                        EnforcementPointWarning,
                        stacklevel=2,
                    )
            except CapabilityNotSupportedError:
                pass

        # 3. Cryptographic keys (AEG-PII-007, AEG-FLT-002, LLR-SPL-002, K-G3 Vault)
        spool_key, spool_key_id = load_spool_key(self._spool_key)
        if self.policy.mode == "ENFORCE" and spool_key is None:
            raise ConfigurationError(
                "Missing required key: AEGIS_SPOOL_KEY (required in ENFORCE mode)"
            )
        require_env_audit = self.policy.mode == "ENFORCE" and bool(
            self.policy.raw.get("enforcement", {}).get("require_persistent_audit_key", False)
        )
        audit_key, audit_key_id = load_or_create_persistent_audit_key(
            self.state_dir,
            explicit_key=self._audit_key,
            require_env_key=require_env_audit,
        )
        vault_key, vault_key_id = load_vault_key(self._vault_key, self._vault_key_id)
        if (
            self.policy.mode == "ENFORCE"
            and bool(self.policy.raw.get("quarantine", {}).get("encrypted_raw_vault", False))
            and vault_key is None
        ):
            raise ConfigurationError(
                "Missing required key: AEGIS_VAULT_KEY "
                "(required when encrypted_raw_vault is enabled in ENFORCE mode)"
            )
        self._resolved_spool_key = spool_key
        self._resolved_spool_key_id = spool_key_id
        self._resolved_audit_key = audit_key
        self._resolved_audit_key_id = audit_key_id
        self._resolved_vault_key = vault_key
        self._resolved_vault_key_id = vault_key_id

        # 4. Instantiate Engine
        self.engine = Engine(
            self.policy.json_str,
            audit_key=audit_key,
            spool_key=spool_key,
            spool_key_id=spool_key_id,
            vault_key=vault_key,
            vault_key_id=vault_key_id,
        )

        # Sync CAS active policy metadata for sibling replicas (T-5)
        try:
            self.adapter.set_active_policy_metadata(
                self.engine.policy_hash(), int(self.policy.raw.get("epoch", 1))
            )
        except Exception:
            pass
        try:
            write_active_policy_state(self.state_dir, self.policy.table_name, self.policy)
        except Exception:
            pass

        # Start in degraded mode during recovery (AEG-PER-004, Section 12.3)
        self.engine.enter_degraded("startup")

        # 5. Load Stage 1 bounds if enabled
        self._load_stage1_bounds()

        # 6. Snapshot recovery or cold start (Section 12.3, LLR-SNP-003, AEG-PER-004)
        snap_dir = self.state_dir / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        snap_path = snap_dir / f"{self.policy.table_name}.aegissnap"

        need_rebuild = False
        rebuild_reason = "cold_start"

        if snap_path.exists():
            try:
                if is_snapshot_encrypted(snap_path):
                    if self._snapshot_key is None:
                        raise SnapshotError(
                            "Snapshot is encrypted with AES-256-GCM but no key provided"
                        )
                    decrypted_bytes = decrypt_snapshot_bytes(
                        snap_path.read_bytes(), self._snapshot_key
                    )
                    dec_tmp = snap_path.with_suffix(f".tmp_dec_{secrets.token_hex(4)}")
                    try:
                        dec_tmp.write_bytes(decrypted_bytes)
                        hdr = self.engine.load_snapshot(str(dec_tmp))
                    finally:
                        dec_tmp.unlink(missing_ok=True)
                else:
                    hdr = self.engine.load_snapshot(str(snap_path))
                snap_wm = str(hdr["watermark"])
                if self.adapter.capabilities().change_feed:
                    cols = self._all_policy_columns()
                    for cs in self.adapter.stream_changes(snap_wm, cols):
                        self.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
                    self.engine.leave_degraded()
                elif str(self.adapter.current_watermark()) == snap_wm:
                    self.engine.leave_degraded()
                else:
                    need_rebuild = True
                    rebuild_reason = "watermark_mismatch_no_change_feed"
            except (
                SnapshotFormatError,
                SnapshotCorruptError,
                SnapshotPolicyMismatchError,
                SnapshotError,
            ) as e:
                logger.warning("Snapshot load failed (%s), falling back to storage rebuild", e)
                need_rebuild = True
                rebuild_reason = "corrupt_snapshot"
            except Exception as e:
                logger.warning(
                    "Unexpected snapshot load failure (%s), falling back to storage rebuild", e
                )
                need_rebuild = True
                rebuild_reason = "load_error"
        else:
            need_rebuild = True
            rebuild_reason = "no_snapshot"

        if need_rebuild:
            if async_rebuild:
                self._rebuild_thread = threading.Thread(
                    target=self._run_rebuild,
                    args=(rebuild_reason,),
                    name="aegis-rebuild",
                    daemon=True,
                )
                self._rebuild_thread.start()
            else:
                self._run_rebuild(rebuild_reason)
        else:
            # Refresh bounds stamped with recovered sequence
            self._load_stage1_bounds()

        # 7. Load Quarantine Index (LLR-REC-001)
        try:
            flt = QuarantineFilter(policy_hash=self.engine.policy_hash())
            q_tbl = self.adapter.read_quarantined(flt)
            if q_tbl.num_rows > 0:
                schema = self.adapter.describe_schema()
                batch, _ = unpack_quarantined_table(q_tbl, schema, keep_audit=True)
                self.engine.quarantine_load(batch)
        except Exception as e:
            logger.debug("Quarantine load skipped or failed: %s", e)

        # 8. Start background snapshotter thread (AEG-PER-002, LLR-SNP-004, AEG-PER-005)
        snap_cfg = self.policy.raw.get("snapshot", {})
        interval_sec = float(snap_cfg.get("interval_seconds", 60.0))
        every_rows = int(snap_cfg.get("every_admitted_rows", 100_000))
        self._snapshotter = Snapshotter(
            self.engine,
            snap_path,
            interval_seconds=interval_sec,
            every_admitted_rows=every_rows,
            snapshot_key=self._snapshot_key,
        )
        self._snapshotter.start()

        # 9. Start background reconciler thread if configured (AEG-QUA-006, LLR-REC-003)
        rec_cfg = self.policy.raw.get("reconciler")
        if rec_cfg is not None:
            rec_period_sec = float(rec_cfg.get("period_seconds", 5.0))
            self._reconciler = Reconciler(self, period_seconds=rec_period_sec)
            self._reconciler.start()

        # 10. Audit Ledger (AEG-AUD-001..005)
        ledger_path = self.state_dir / "ledger" / f"{self.policy.table_name}.jsonl"
        self._ledger = AuditLedger(ledger_path)

        # 11. Start background hydrator thread if change feed supported (AEG-ENF-003)
        if self.adapter.capabilities().change_feed:
            self._hydrator = Hydrator(self, period_seconds=2.0)
            self._hydrator.start()

        # 12. Quarantine store encryption check (AEG-QUA-004)
        if self.policy.mode == "ENFORCE":
            is_enc = getattr(self.adapter, "is_encrypted_at_rest", lambda: False)()
            if not is_enc:
                warnings.warn(
                    "Quarantine store encryption at rest cannot be verified",
                    UserWarning,
                    stacklevel=2,
                )

        self._is_open = True

    def _load_stage1_bounds(self) -> None:
        """Load or refresh Stage 1 bounds from adapter stamped with current engine sequence."""
        if (
            self.policy.stage1_enabled
            and self.adapter.capabilities().stage1_bounds
            and self.engine is not None
        ):
            try:
                numeric_qis = [
                    q["column"]
                    for q in self.policy.quasi_identifiers
                    if str(q.get("type", "")).lower()
                    in ("integer", "float", "decimal", "date", "timestamp")
                ]
                if numeric_qis:
                    bounds = self.adapter.stage1_bounds(numeric_qis)
                    self.engine.set_stage1_bounds(
                        bounds.watermark, bounds.table, bounds.coverage_ok
                    )
            except Exception as e:
                logger.debug("Stage 1 bounds load skipped or failed: %s", e)

    def _run_rebuild(self, reason: str = "rebuild") -> None:
        """Perform storage rebuild to populate Stage 2 trie and baseline report.

        Covers AEG-PER-004 and LLR-BLD-001..004.
        """
        assert self.engine is not None
        self.engine.enter_degraded(reason)
        cols = self._all_policy_columns()
        wm, reader = self.adapter.open_snapshot(cols)
        self.engine.build_begin(wm)
        for batch in reader:
            if batch.num_rows > 0:
                self.engine.build_feed(batch)
        report = self.engine.build_finish()

        # Save baseline report (LLR-BLD-004, AEG-PER-006)
        try:
            reports_dir = self.state_dir / "reports"
            reports_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            safe_wm = wm.replace("/", "_")
            report_path = reports_dir / f"baseline-{safe_wm}.json"
            fd = os.open(str(report_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(fd, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
        except Exception as e:
            logger.warning("Failed to write baseline report: %s", e)

        # If test wants to pause before finalizing rebuild
        if self._rebuild_pause_event is not None:
            self._rebuild_pause_event.wait()

        # Catch up change feed if supported
        if self.adapter.capabilities().change_feed:
            with self._commit_lock:
                while True:
                    cur_wm = self.engine.watermark()
                    changes = list(self.adapter.stream_changes(cur_wm, cols))
                    if not changes:
                        break
                    for cs in changes:
                        self.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
                self.engine.leave_degraded()
        else:
            self.engine.leave_degraded()

        self._load_stage1_bounds()

    def wait_for_rebuild(self, timeout: float | None = None) -> None:
        """Wait for background storage rebuild to finish, if running."""
        if self._rebuild_thread is not None and self._rebuild_thread.is_alive():
            self._rebuild_thread.join(timeout=timeout)

    @property
    def spool_bytes(self) -> int:
        """Total bytes of emergency spool files on disk (LLR-SPL-003)."""
        if self.engine is None:
            return 0
        return self.engine.spool_bytes(str(self.spool_dir))

    def drain_spool(self) -> list[AdmissionResult]:
        """Drain emergency spool files in sequence order (LLR-SPL-005, S16)."""
        if not self._is_open or self.engine is None:
            raise RuntimeError("AegisGate must be opened before draining spool")

        table_spool_dir = self.spool_dir / self.policy.table_name
        if not table_spool_dir.exists():
            return []

        spool_files = sorted(table_spool_dir.glob("*.aegisspool"))
        results: list[AdmissionResult] = []

        for sp_path in spool_files:
            try:
                hdr, rb = self.engine.spool_read(str(sp_path))
            except Exception as e:
                logger.warning("Failed to read spool file %s: %s", sp_path, e)
                continue
            batch_id = str(hdr.get("batch_id", ""))
            if not batch_id:
                continue
            res = self.admit(rb, batch_id=batch_id)
            results.append(res)
            # Delete file only after successful commit (LLR-SPL-005)
            if res.verdict != BatchVerdict.SPOOLED:
                try:
                    sp_path.unlink(missing_ok=True)
                    # fsync directory per LLR-SPL-005
                    dir_fd = os.open(
                        str(table_spool_dir),
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
                    )
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except Exception as e:
                    logger.warning("Failed to unlink drained spool file %s: %s", sp_path, e)

        return results

    def close(self) -> None:
        """Stop background threads, write final snapshot, and close adapter."""
        if not self._is_open:
            return

        if self._reconciler is not None:
            self._reconciler.stop()
            self._reconciler = None

        if self._snapshotter is not None:
            self._snapshotter.stop()
            self._snapshotter = None
        elif self.engine is not None:
            snap_dir = self.state_dir / "snapshots"
            snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            snap_path = snap_dir / f"{self.policy.table_name}.aegissnap"
            try:
                self.engine.write_snapshot(str(snap_path))
            except Exception as e:
                logger.warning("Failed to write final snapshot: %s", e)

        if self._hydrator is not None:
            self._hydrator.stop()
            self._hydrator = None

        if self._ledger is not None:
            self._ledger.close()
            self._ledger = None

        if self._rebuild_thread is not None and self._rebuild_thread.is_alive():
            self._rebuild_thread.join(timeout=5.0)
            self._rebuild_thread = None

        self.adapter.close()
        self._is_open = False

    def get_metrics(self) -> dict[str, float]:
        """Return engine and gate metrics per AEG-OBS-001."""
        m: dict[str, float] = {}
        if self.engine is not None:
            m.update(self.engine.metrics())
        if self._snapshotter is not None:
            m["snapshot_count"] = float(self._snapshotter.snapshot_count)
            m["snapshot_failures"] = float(self._snapshotter.failure_count)
            snap_age = time.monotonic() - self._snapshotter._last_snapshot_time
            m["aegis_snapshot_age_seconds"] = max(0.0, float(snap_age))
        else:
            m["aegis_snapshot_age_seconds"] = 0.0

        if self.spool_dir.exists():
            sp_files = list(self.spool_dir.glob("*.aegisspool"))
            m["aegis_spool_batches"] = float(len(sp_files))
        else:
            m["aegis_spool_batches"] = 0.0

        m["aegis_trie_watermark_lag_seconds"] = max(
            0.0, float(time.time() - self._watermark_timestamp)
        )
        m["aegis_erosion_events_total"] = float(len(self._erosion_events))
        m["aegis_foreign_writes_detected_total"] = float(self._foreign_writes_detected)
        m["aegis_reconciler_released_total"] = float(self._reconciler_released_total)
        m["aegis_policy_epoch"] = float(int(self.policy.raw.get("epoch", 1)))
        try:
            agg = self.inspect_aggregates()
            m["aegis_quarantine_oldest_age_seconds"] = float(
                agg.get("oldest_quarantine_age_seconds", 0.0)
            )
        except Exception:
            m["aegis_quarantine_oldest_age_seconds"] = 0.0

        if self._quarantined_by_reason:
            for r, cnt in self._quarantined_by_reason.items():
                m[f'aegis_rows_quarantined_total{{reason="{r}"}}'] = float(cnt)
        else:
            m['aegis_rows_quarantined_total{reason="BELOW_K"}'] = m.get(
                "aegis_rows_quarantined_total", 0.0
            )

        if self._spooled_by_reason:
            for r, cnt in self._spooled_by_reason.items():
                m[f'aegis_rows_spooled_total{{reason="{r}"}}'] = float(cnt)
        else:
            m['aegis_rows_spooled_total{reason="ENGINE_FAULT"}'] = m.get(
                "aegis_rows_spooled_total", 0.0
            )

        if self._batches_refused_by_error:
            for err, cnt in self._batches_refused_by_error.items():
                m[f'aegis_batches_refused_total{{error="{err}"}}'] = float(cnt)
        else:
            m['aegis_batches_refused_total{error="none"}'] = m.get(
                "aegis_batches_refused_total", 0.0
            )

        cliques = self.policy.raw.get("stage1", {}).get("cliques", [])
        if cliques:
            for idx in range(len(cliques)):
                m[f'aegis_stage1_knockout_ratio{{clique="{idx}"}}'] = 0.0
        else:
            m['aegis_stage1_knockout_ratio{clique="0"}'] = 0.0

        return m

    def serve_metrics(self, port: int, addr: str = "0.0.0.0") -> Any:
        """Start Prometheus HTTP metrics exporter per LLR-MET-002."""
        from prometheus_client import start_http_server

        from aegis.metrics import register_collector

        register_collector(self)
        return start_http_server(port, addr=addr)

    def _all_policy_columns(self) -> list[str]:
        cols = [q["column"] for q in self.policy.quasi_identifiers]
        for ident in self.policy.identifiers:
            if ident.get("form") in ("REMOVED", "DIRECT_REMOVED"):
                continue
            c = ident.get("column")
            if c and c not in cols:
                cols.append(c)
        for c in self.policy.operational_columns:
            if c not in cols:
                cols.append(c)
        for c in self.policy.sensitive_columns:
            if c not in cols:
                cols.append(c)
        if self.policy.entity_key and self.policy.entity_key not in cols:
            cols.append(self.policy.entity_key)
        return cols

    def _make_spooled_result(
        self,
        batch_id: str,
        batch: pa.RecordBatch | pa.Table,
        elapsed_seconds: float,
        watermark: str,
    ) -> AdmissionResult:
        n = batch.num_rows
        counts: Mapping[str, int] = {
            "total": n,
            "admitted": 0,
            "quarantined": 0,
            "spooled": n,
            "engine_fault": n,
        }
        return AdmissionResult(
            batch_id=batch_id,
            verdict=BatchVerdict.SPOOLED,
            total_records=n,
            admitted_count=0,
            quarantined_count=0,
            spooled_count=n,
            watermark=watermark,
            row_verdicts=["SPOOLED"] * n,
            row_reasons=["ENGINE_FAULT"] * n,
            counts=counts,
            elapsed_seconds=elapsed_seconds,
        )

    def admit(
        self,
        batch: pa.RecordBatch | pa.Table,
        batch_id: str,
    ) -> AdmissionResult:
        """Evaluate and atomically commit or quarantine an incoming batch.

        Caller Contract (AEG-FLT-004 / I4):
        - Any exception, timeout, or process crash means 'not admitted'.
        - The caller MUST NOT write the batch by other means.
        - Retries should be submitted through `admit()` with the same `batch_id`
          (enforced idempotently by the adapter).
        - If the emergency spool capacity is exceeded, SpoolFullError is raised
          as back-pressure; data is never dropped.
        """
        # 1. Validate batch_id
        if not batch_id or len(batch_id) > 200 or not _BATCH_ID_REGEX.match(batch_id):
            raise ValueError(
                f"batch_id must be non-empty, <= 200 chars, matching [A-Za-z0-9._:#-], "
                f"got '{batch_id}'"
            )

        if not self._is_open or self.engine is None:
            raise RuntimeError("AegisGate must be opened before admitting batches")

        # 2. Gate evaluation (releases GIL per LLR-PY-002, LLR-CON-003)
        # Batch refusals (SchemaMismatch, UnclassifiedColumn, ScrubVerification, BatchRejected)
        # propagate to caller without writing or spooling (LLR-ORC-002).
        opts_batch_id_column = self.adapter.capabilities().batch_id_column
        eval_input = self._prepare_eval_input(batch)
        try:
            plan = self.engine.evaluate(eval_input, batch_id, batch_id_column=opts_batch_id_column)
        except IndexInconsistencyError:
            try:
                self.engine.spool_write(str(self.spool_dir), batch, batch_id, "INDEX_INCONSISTENCY")
            except SpoolFullError:
                self._run_rebuild(reason="index_inconsistency")
                raise
            except Exception as spool_err:
                logger.error("Failed to spool batch on IndexInconsistencyError: %s", spool_err)
            self._run_rebuild(reason="index_inconsistency")
            raise

        # AEG-ENF-004: Fail closed if class was marked overcounted by verify-index
        if self._failed_closed_classes:
            counts_res = self.engine.query_class_counts(eval_input)
            cids = {cid for cid, _ in counts_res if cid}
            if cids.intersection(self._failed_closed_classes):
                logger.warning(
                    "table=%s batch_id=%s failed_closed due to overcounted classes",
                    self.policy.table_name,
                    batch_id,
                )
                self.engine.spool_write(str(self.spool_dir), batch, batch_id, "INDEX_INCONSISTENCY")
                return self._make_spooled_result(
                    batch_id, batch, plan.elapsed_seconds, plan.base_watermark
                )

        # 3. Spool plan.spooled rows (e.g. from memory pressure or degraded mode)
        if plan.spooled is not None and plan.spooled.num_rows > 0:
            spool_reason = (
                "DEGRADED_MODE" if self.engine.degraded() is not None else "MEMORY_PRESSURE"
            )
            self.engine.spool_write(
                str(self.spool_dir), plan.spooled, f"{batch_id}#spool", spool_reason
            )

        # 4. Commit and apply under commit lock
        with self._commit_lock:
            self.engine.validate_plan(plan)
            expected_watermark = plan.base_watermark
            commit_res = None

            for attempt in range(1, 5):
                try:
                    adm_to_commit = self._stamp_epoch_column(plan.admitted)
                    metadata = {
                        "batch_id": batch_id,
                        "policy_hash": self.engine.policy_hash(),
                        "policy_epoch": str(int(self.policy.raw.get("epoch", 1))),
                        "aegis_version": str(aegis.__version__),
                    }
                    commit_res = self.adapter.commit(
                        adm_to_commit,
                        plan.quarantined,
                        batch_id,
                        expected_watermark=expected_watermark,
                        metadata=metadata,
                    )
                    break
                except StalePolicyEpochError:
                    # Sibling replica saw policy migration/epoch cutover (T-5): reload & re-evaluate
                    if attempt == 4:
                        raise
                    if not self._reload_from_active_policy_unlocked():
                        raise
                    eval_input = self._prepare_eval_input(batch)
                    plan = self.engine.evaluate(
                        eval_input, batch_id, batch_id_column=opts_batch_id_column
                    )
                    self.engine.validate_plan(plan)
                    expected_watermark = self.engine.watermark()
                except CommitConflictError:
                    if attempt == 4:
                        if self.policy.mode == "SHADOW":
                            raise CommitFailedError(
                                "Commit conflict retry limit exhausted in SHADOW mode"
                            )
                        # Spool whole batch with ENGINE_FAULT per LLR-ORC-001
                        try:
                            self.engine.spool_write(
                                str(self.spool_dir), batch, batch_id, "ENGINE_FAULT"
                            )
                        except SpoolFullError:
                            raise
                        except Exception as spool_err:
                            raise CommitFailedError(
                                "Commit conflict exhaustion and spooling also failed"
                            ) from spool_err
                        return self._make_spooled_result(
                            batch_id, batch, plan.elapsed_seconds, expected_watermark
                        )

                    # Hydrate changes
                    if self.adapter.capabilities().change_feed:
                        cols = self._all_policy_columns()
                        had_deletions = False
                        for cs in self.adapter.stream_changes(self.engine.watermark(), cols):
                            if cs.deleted is not None and cs.deleted.num_rows > 0:
                                had_deletions = True
                            self.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
                        if (
                            had_deletions
                            or self.policy.subject_model == "ENTITY"
                            or bool(self.policy.raw.get("burst"))
                        ):
                            eval_input = self._prepare_eval_input(batch)
                            plan = self.engine.evaluate(
                                eval_input, batch_id, batch_id_column=opts_batch_id_column
                            )
                            if plan.spooled is not None and plan.spooled.num_rows > 0:
                                self.engine.spool_write(
                                    str(self.spool_dir),
                                    plan.spooled,
                                    f"{batch_id}#spool",
                                    "MEMORY_PRESSURE",
                                )
                    expected_watermark = self.engine.watermark()
                except Exception as exc:
                    if self.policy.mode == "SHADOW":
                        raise CommitFailedError(
                            f"Storage commit failed in SHADOW mode: {exc}"
                        ) from exc
                    # Non-conflict error from storage: spool whole batch with ENGINE_FAULT
                    # (LLR-ORC-001, LLR-SPL-002)
                    try:
                        self.engine.spool_write(
                            str(self.spool_dir), batch, batch_id, "ENGINE_FAULT"
                        )
                    except SpoolFullError:
                        raise
                    except Exception as spool_err:
                        raise CommitFailedError(
                            f"Storage commit failed and spooling also failed: {exc}"
                        ) from spool_err
                    return self._make_spooled_result(
                        batch_id, batch, plan.elapsed_seconds, expected_watermark
                    )

            assert commit_res is not None
            if not commit_res.already_committed:
                candidates = self.engine.apply(plan, commit_res.new_watermark)
            else:
                candidates = []

        # 5. Outside lock notifications
        if not commit_res.already_committed:
            if self._reconciler is not None:
                self._reconciler.notify(candidates)
            if self._snapshotter is not None:
                self._snapshotter.notify(plan.counts.get("admitted", 0))

        # 6. Logging per Section 9.2 (no QI/PII literals!)
        adm_cnt = 0 if commit_res.already_committed else plan.counts.get("admitted", 0)
        q_cnt = 0 if commit_res.already_committed else plan.counts.get("quarantined", 0)
        sp_cnt = 0 if commit_res.already_committed else plan.counts.get("spooled", 0)

        if not commit_res.already_committed:
            self._watermark_timestamp = time.time()
            for r in plan.row_reasons.to_pylist():
                if r:
                    self._quarantined_by_reason[r] = self._quarantined_by_reason.get(r, 0) + 1

            if self._ledger is not None:
                q_records = []
                if plan.quarantined is not None and plan.quarantined.num_rows > 0:
                    for r in range(plan.quarantined.num_rows):
                        row_id = (
                            str(plan.quarantined["_aegis_row_id"][r].as_py())
                            if "_aegis_row_id" in plan.quarantined.schema.names
                            else f"row_{r}"
                        )
                        row_dict = {
                            f.name: str(plan.quarantined[f.name][r].as_py())
                            for f in plan.quarantined.schema
                        }
                        c_hash = hmac.new(
                            self._resolved_audit_key or b"\x00" * 32,
                            json.dumps(row_dict, sort_keys=True).encode("utf-8"),
                            hashlib.sha256,
                        ).digest()
                        q_records.append((row_id, c_hash))
                self._ledger.append_batch_decision(
                    batch_id=batch_id,
                    policy_hash=self.engine.policy_hash(),
                    watermark_before=expected_watermark,
                    watermark_after=commit_res.new_watermark,
                    counts=plan.counts,
                    reasons=dict(self._quarantined_by_reason),
                    quarantined_records=q_records,
                )

        logger.info(
            "table=%s batch_id=%s rows=%d admitted=%d quarantined=%d seconds=%.4f",
            self.policy.table_name,
            batch_id,
            batch.num_rows,
            adm_cnt,
            q_cnt,
            plan.elapsed_seconds,
        )

        if q_cnt > 0:
            first_reason = next((r for r in plan.row_reasons.to_pylist() if r), "BELOW_K")
            logger.warning(
                "table=%s batch_id=%s quarantined=%d reason=%s",
                self.policy.table_name,
                batch_id,
                q_cnt,
                first_reason,
            )

        return AdmissionResult(
            batch_id=batch_id,
            verdict=BatchVerdict(plan.verdict),
            total_records=batch.num_rows,
            admitted_count=adm_cnt,
            quarantined_count=q_cnt,
            spooled_count=sp_cnt,
            watermark=commit_res.new_watermark,
            row_verdicts=plan.row_verdicts,
            row_reasons=plan.row_reasons,
            counts=plan.counts,
            elapsed_seconds=plan.elapsed_seconds,
        )

    def reconcile(self, candidates: Sequence[str] | None = None) -> list[AdmissionResult]:
        """Trigger reconciliation of candidate classes (or all classes) immediately."""
        if not self._is_open or self.engine is None:
            return []
        rec = self._reconciler if self._reconciler is not None else Reconciler(self)
        results = rec.reconcile(candidates)
        for r in results:
            self._reconciler_released_total += r.admitted_count
        return results

    def reevaluate_quarantine(
        self,
        filter_policy_hash: Optional[str] = None,
        *,
        limit: Optional[int] = None,
    ) -> list[AdmissionResult]:
        """Re-evaluate rows quarantined under previous policy hashes (AEG-QUA-007, K-G5).

        Rows admitted are committed to protected table and marked RELEASED in quarantine
        (shredding `_aegis_raw_vault`). Rows still quarantined are updated in-place under
        the active policy hash while strictly preserving original `_aegis_quarantined_at`.
        """
        if not self._is_open or self.engine is None:
            return []

        active_hash = self.engine.policy_hash()
        flt = QuarantineFilter(
            policy_hash=filter_policy_hash,
            state="QUARANTINED",
            reason=None,
            limit=limit,
        )
        q_tbl = self.adapter.read_quarantined(flt)
        if q_tbl.num_rows == 0:
            return []

        if filter_policy_hash is None and "_aegis_policy_hash" in q_tbl.schema.names:
            import pyarrow.compute as pc

            mask = pc.not_equal(q_tbl["_aegis_policy_hash"], active_hash)
            q_tbl = q_tbl.filter(mask)
            if q_tbl.num_rows == 0:
                return []

        schema = self.adapter.describe_schema()
        clean_batch, row_ids = unpack_quarantined_table(q_tbl, schema, keep_audit=False)
        if clean_batch.num_rows == 0:
            return []

        results: list[AdmissionResult] = []
        caps = self.adapter.capabilities()
        chunk_size = 1000
        epoch = int(self.policy.raw.get("epoch", 1))

        for offset in range(0, clean_batch.num_rows, chunk_size):
            clen = min(chunk_size, clean_batch.num_rows - offset)
            chunk = self._prepare_eval_input(clean_batch.slice(offset, clen))
            chunk_raw_q = q_tbl.slice(offset, clen)
            chunk_row_ids = row_ids[offset : offset + clen]
            ids_hash = hashlib.sha256("".join(chunk_row_ids).encode()).hexdigest()[:20]
            reeval_batch_id = f"reeval-{ids_hash}"

            with self._commit_lock:
                plan = self.engine.evaluate(
                    chunk,
                    reeval_batch_id,
                    batch_id_column=caps.batch_id_column,
                    path="auto",
                    release=False,
                )
                expected_watermark = self.engine.watermark()
                commit_res = None

                for attempt in range(1, 5):
                    verdicts = [str(v) for v in plan.row_verdicts.to_pylist()]
                    admitted_row_ids = [
                        chunk_row_ids[i] for i, v in enumerate(verdicts) if v == "ADMITTED"
                    ]
                    stay_indices = [i for i, v in enumerate(verdicts) if v != "ADMITTED"]
                    try:
                        adm_to_commit = self._stamp_epoch_column(plan.admitted)
                        commit_res = self.adapter.commit(
                            adm_to_commit,
                            None,
                            reeval_batch_id,
                            expected_watermark=expected_watermark,
                            metadata={
                                "reevaluate": "true",
                                "policy_hash": active_hash,
                                "policy_epoch": str(epoch),
                            },
                            released_row_ids=admitted_row_ids if admitted_row_ids else None,
                        )
                        if (
                            plan.quarantined is not None
                            and plan.quarantined.num_rows > 0
                            and stay_indices
                        ):
                            orig_stay_slice = chunk_raw_q.take(stay_indices)
                            upd_stay = preserve_quarantine_timestamps(
                                plan.quarantined, orig_stay_slice, keep_original_identity=True
                            )
                            self.adapter.update_quarantine_rows(
                                upd_stay, active_hash, f"{reeval_batch_id}-qupd"
                            )
                        break
                    except StalePolicyEpochError:
                        if attempt == 4 or not self._reload_from_active_policy_unlocked():
                            raise
                        active_hash = self.engine.policy_hash()
                        chunk = self._prepare_eval_input(clean_batch.slice(offset, clen))
                        plan = self.engine.evaluate(
                            chunk,
                            reeval_batch_id,
                            batch_id_column=caps.batch_id_column,
                            path="auto",
                            release=False,
                        )
                        expected_watermark = self.engine.watermark()
                    except CommitConflictError:
                        if attempt == 4:
                            raise
                        if self.adapter.capabilities().change_feed:
                            cols = self._all_policy_columns()
                            for cs in self.adapter.stream_changes(self.engine.watermark(), cols):
                                self.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
                        plan = self.engine.evaluate(
                            chunk,
                            reeval_batch_id,
                            batch_id_column=caps.batch_id_column,
                            path="auto",
                            release=False,
                        )
                        expected_watermark = self.engine.watermark()

                assert commit_res is not None
                candidates: list[str] = []
                if not commit_res.already_committed:
                    candidates = self.engine.apply(plan, commit_res.new_watermark)
                    if self._ledger is not None:
                        self._ledger.append_entry(
                            event_type="REEVALUATE",
                            batch_id=reeval_batch_id,
                            policy_hash=active_hash,
                            watermark_before=expected_watermark,
                            watermark_after=commit_res.new_watermark,
                            counts=plan.counts,
                            reasons={},
                            details={
                                "released_rows": len(admitted_row_ids),
                                "remaining_quarantined": len(stay_indices),
                            },
                        )

            if candidates and self._reconciler is not None:
                self._reconciler.notify(candidates)

            adm_cnt = plan.counts.get("admitted", 0)
            res = AdmissionResult(
                batch_id=reeval_batch_id,
                verdict=BatchVerdict(plan.verdict),
                total_records=chunk.num_rows,
                admitted_count=adm_cnt,
                quarantined_count=plan.counts.get("quarantined", 0),
                spooled_count=plan.counts.get("spooled", 0),
                watermark=commit_res.new_watermark,
                row_verdicts=plan.row_verdicts,
                row_reasons=plan.row_reasons,
                counts=plan.counts,
                elapsed_seconds=plan.elapsed_seconds,
            )
            results.append(res)

        return results

    def _prepare_eval_input(self, batch: pa.RecordBatch | pa.Table) -> pa.RecordBatch | pa.Table:
        """Apply epoch-scoped entity pseudonymization when epoch > 1 unless cross-linked."""
        epoch = int(self.policy.raw.get("epoch", 1))
        if (
            self.policy.subject_model == "ENTITY"
            and self.policy.entity_key
            and epoch > 1
            and not bool(self.policy.raw.get("allow_cross_epoch_entity_link", False))
            and self._resolved_audit_key is not None
        ):
            return rekey_entity_column(
                batch, self.policy.entity_key, self._resolved_audit_key, epoch
            )
        return batch

    def _stamp_epoch_column(self, admitted: Optional[pa.RecordBatch]) -> Optional[pa.RecordBatch]:
        """Attach `_aegis_policy_epoch` when target table carries epoch tracking or epoch > 1."""
        if admitted is None or admitted.num_rows == 0:
            return admitted
        epoch = int(self.policy.raw.get("epoch", 1))
        if "_aegis_policy_epoch" in admitted.schema.names:
            idx = admitted.schema.get_field_index("_aegis_policy_epoch")
            arr = pa.array([epoch] * admitted.num_rows, type=pa.int64())
            return pa.RecordBatch.from_arrays(
                [admitted.column(i) if i != idx else arr for i in range(admitted.num_columns)],
                schema=admitted.schema,
            )
        if epoch > 1 or "_aegis_policy_epoch" in self.adapter.describe_schema().names:
            return admitted.append_column(
                pa.field("_aegis_policy_epoch", pa.int64(), nullable=True),
                pa.array([epoch] * admitted.num_rows, type=pa.int64()),
            )
        return admitted

    def _pause_background_threads(self) -> None:
        if self._reconciler is not None:
            self._reconciler.stop()
        if self._snapshotter is not None:
            self._snapshotter.stop()
        if self._hydrator is not None:
            self._hydrator.stop()

    def _resume_background_threads(self) -> None:
        snap_dir = self.state_dir / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        snap_path = snap_dir / f"{self.policy.table_name}.aegissnap"
        if self._snapshotter is not None and self.engine is not None:
            snap_cfg = self.policy.raw.get("snapshot", {})
            self._snapshotter = Snapshotter(
                self.engine,
                snap_path,
                interval_seconds=float(snap_cfg.get("interval_seconds", 60.0)),
                every_admitted_rows=int(snap_cfg.get("every_admitted_rows", 100_000)),
                snapshot_key=self._snapshot_key,
            )
            self._snapshotter.start()
        if self._reconciler is not None:
            rec_cfg = self.policy.raw.get("reconciler") or {}
            self._reconciler = Reconciler(
                self, period_seconds=float(rec_cfg.get("period_seconds", 5.0))
            )
            self._reconciler.start()
        if self._hydrator is not None and self.adapter.capabilities().change_feed:
            self._hydrator = Hydrator(self, period_seconds=2.0)
            self._hydrator.start()

    def _swap_engine_unlocked(self, new_policy: Policy) -> None:
        """Instantiate a fresh Engine for `new_policy` preserving resolved keys."""
        self.policy = new_policy
        self.engine = Engine(
            new_policy.json_str,
            audit_key=self._resolved_audit_key,
            spool_key=self._resolved_spool_key,
            spool_key_id=self._resolved_spool_key_id,
            vault_key=self._resolved_vault_key,
            vault_key_id=self._resolved_vault_key_id,
        )

    def _reload_from_active_policy_unlocked(self) -> bool:
        """Reload gate policy & trie state from `state_dir/active_policy.json` (T-5)."""
        active_file = self.state_dir / "active_policy.json"
        if not active_file.exists():
            return False
        new_policy = Policy.load(active_file)
        self._swap_engine_unlocked(new_policy)
        snap_path = self.state_dir / "snapshots" / f"{new_policy.table_name}.aegissnap"
        assert self.engine is not None
        loaded = False
        if snap_path.exists():
            try:
                if is_snapshot_encrypted(snap_path) and self._snapshot_key is not None:
                    dec = decrypt_snapshot_bytes(snap_path.read_bytes(), self._snapshot_key)
                    dec_tmp = snap_path.with_suffix(f".tmp_rel_{secrets.token_hex(4)}")
                    try:
                        dec_tmp.write_bytes(dec)
                        self.engine.load_snapshot(str(dec_tmp))
                    finally:
                        dec_tmp.unlink(missing_ok=True)
                else:
                    self.engine.load_snapshot(str(snap_path))
                loaded = True
            except Exception:
                loaded = False
        if not loaded:
            cols = self._all_policy_columns()
            wm, reader = self.adapter.open_snapshot(cols)
            self.engine.build_begin(wm)
            for b in reader:
                if b.num_rows > 0:
                    self.engine.build_feed(b)
            self.engine.build_finish()
        self._load_stage1_bounds()
        try:
            flt = QuarantineFilter(
                policy_hash=self.engine.policy_hash(), state="QUARANTINED", reason=None
            )
            q_tbl = self.adapter.read_quarantined(flt)
            if q_tbl.num_rows > 0:
                q_batch, _ = unpack_quarantined_table(
                    q_tbl, self.adapter.describe_schema(), keep_audit=True
                )
                self.engine.quarantine_load(q_batch)
        except Exception:
            pass
        return True

    def reload_policy(self, new_policy: Optional[Policy] = None) -> dict[str, Any]:
        """Thread-safely hot-swap active gate policy and reload trie state (T-5)."""
        if not self._is_open or self.engine is None:
            raise RuntimeError("AegisGate must be opened before reloading policy")
        self._pause_background_threads()
        try:
            with self._commit_lock:
                if new_policy is not None:
                    old_epoch = int(self.policy.raw.get("epoch", 1))
                    new_epoch = int(new_policy.raw.get("epoch", old_epoch))
                    self.adapter.set_active_policy_metadata(new_policy.policy_hash, new_epoch)
                    write_active_policy_state(self.state_dir, new_policy.table_name, new_policy)
                ok = self._reload_from_active_policy_unlocked()
                return {
                    "reloaded": ok,
                    "policy_hash": self.engine.policy_hash() if self.engine else None,
                    "policy_epoch": int(self.policy.raw.get("epoch", 1)),
                }
        finally:
            self._resume_background_threads()

    def migrate_policy(
        self,
        new_policy: Policy,
        *,
        keyring: Optional[dict[str, bytes]] = None,
        revoked_windows: Optional[Sequence[int]] = None,
        allow_cross_epoch_entity_link: bool = False,
    ) -> dict[str, Any]:
        """Execute dual-mode migration (PURE_COARSENING rewrite or BOUNDARY_SHIFT epoch cutover)."""
        return _migrate_policy(
            self,
            new_policy,
            keyring=keyring,
            revoked_windows=revoked_windows,
            allow_cross_epoch_entity_link=allow_cross_epoch_entity_link,
        )

    def inspect_aggregates(self) -> dict[str, Any]:
        """Return strictly k-suppressed operational quarantine and trie aggregates (K-G6)."""
        return _inspect_aggregates(self)

    @property
    def is_open(self) -> bool:
        """Return True if the gate has been opened."""
        return self._is_open

    def retract(
        self,
        rows: pa.Table | pa.RecordBatch,
        batch_id: str,
    ) -> CommitResult:
        """Retract rows following the decrement-first protocol per AEG-DEL-001."""
        if not self._is_open or self.engine is None:
            raise RuntimeError("AegisGate must be opened before retracting rows")

        if isinstance(rows, pa.Table):
            rb = (
                rows.combine_chunks().to_batches()[0]
                if rows.num_rows > 0
                else pa.RecordBatch.from_pylist([], schema=rows.schema)
            )
            tbl = rows
        else:
            rb = rows
            tbl = pa.Table.from_batches([rb])

        with self._commit_lock:
            current_wm = self.engine.watermark()

            # 1. Decrement trie first (AEG-DEL-001)
            raw_erosions = self.engine.retract(rb, current_wm)
            for item in raw_erosions:
                event = ErosionEvent(
                    class_id=str(item["class_id"]),
                    previous_count=int(str(item["previous_count"])),
                    current_count=int(str(item["current_count"])),
                    watermark=str(item["watermark"]),
                    created_at=str(item["created_at"]),
                )
                self._record_erosion_event(event)

            # Persist decremented state synchronously to disk before storage deletion
            # to guarantee trie_count(t) <= c_hist^W(t) across arbitrary crashes (Theorem 6)
            if self._snapshotter is not None:
                try:
                    self._snapshotter.write_snapshot_now()
                except Exception as snap_exc:
                    if self.policy.mode == "ENFORCE" and getattr(
                        self._snapshotter, "strict", False
                    ):
                        try:
                            self.engine.undo_retract(rb)
                        except Exception:
                            pass
                        raise CommitFailedError(
                            f"Failed to persist pre-deletion snapshot: {snap_exc}"
                        ) from snap_exc

            # 2. Delete in storage
            try:
                commit_res = self.adapter.delete(tbl, batch_id)
            except Exception as exc:
                # If delete failed without committing, re-increment is permitted
                try:
                    self.engine.undo_retract(rb)
                    if self._snapshotter is not None:
                        try:
                            self._snapshotter.write_snapshot_now()
                        except Exception:
                            pass
                except Exception:
                    pass  # Safe: staying decremented is safe per AEG-DEL-001
                raise CommitFailedError(f"Storage delete failed during retract: {exc}") from exc

            # 3. Advance watermark and write post-retraction snapshot to avoid replay double-dec.
            if hasattr(self.engine, "set_watermark"):
                self.engine.set_watermark(commit_res.new_watermark)
            if self._snapshotter is not None:
                try:
                    self._snapshotter.write_snapshot_now()
                except Exception:
                    pass

            # Record in ledger (AEG-AUD-001)
            if self._ledger is not None:
                self._ledger.append_entry(
                    event_type="RETRACT",
                    batch_id=batch_id,
                    policy_hash=self.engine.policy_hash(),
                    watermark_before=current_wm,
                    watermark_after=commit_res.new_watermark,
                    counts={"deleted": rb.num_rows},
                    reasons={},
                )

            return commit_res

    def update(
        self,
        old_rows: pa.Table | pa.RecordBatch,
        new_rows: pa.RecordBatch | pa.Table,
        batch_id: str,
    ) -> AdmissionResult:
        """An UPDATE that changes QI values is a delete followed by an insert (AEG-DEL-005)."""
        self.retract(old_rows, f"{batch_id}#retract")
        return self.admit(new_rows, batch_id)

    def _record_erosion_event(self, event: ErosionEvent) -> None:
        """Record an ErosionEvent to metrics, logs, and ledger (AEG-DEL-003)."""
        self._erosion_events.append(event)
        logger.warning(
            "table=%s event=ErosionEvent class_id=%s previous_count=%d "
            "current_count=%d watermark=%s",
            self.policy.table_name,
            event.class_id,
            event.previous_count,
            event.current_count,
            event.watermark,
        )
        if self._ledger is not None and self.engine is not None:
            self._ledger.append_erosion(
                class_id=event.class_id,
                previous_count=event.previous_count,
                current_count=event.current_count,
                watermark=event.watermark,
                policy_hash=self.engine.policy_hash(),
            )

    def open_erosion_events(self) -> list[ErosionEvent]:
        """Return list of open erosion events (AEG-DEL-004)."""
        return list(self._erosion_events)

    def hydrate(self) -> int:
        """Execute a change hydration cycle immediately (AEG-ENF-003)."""
        if self._hydrator is not None:
            return self._hydrator.hydrate_once()
        return 0

    def erase_quarantine(
        self,
        *,
        entity_token: Optional[str] = None,
        batch_id: Optional[str] = None,
    ) -> int:
        """Erase quarantined records by entity token or batch ID (AEG-QUA-008)."""
        if not self._is_open or self.engine is None:
            raise RuntimeError("AegisGate must be opened before erasing quarantine")

        flt = QuarantineFilter(state="QUARANTINED", reason=None)
        q_tbl = self.adapter.read_quarantined(flt)
        if q_tbl.num_rows == 0:
            return 0

        erased_count = 0
        row_ids_to_remove: list[str] = []
        affected_class_ids: set[str] = set()
        has_cid = "_aegis_class_id" in q_tbl.schema.names
        if batch_id is not None and "_aegis_batch_id" in q_tbl.schema.names:
            for r in range(q_tbl.num_rows):
                if q_tbl["_aegis_batch_id"][r].as_py() == batch_id:
                    row_ids_to_remove.append(str(q_tbl["_aegis_row_id"][r].as_py()))
                    if has_cid:
                        affected_class_ids.add(str(q_tbl["_aegis_class_id"][r].as_py()))
        elif (
            entity_token is not None
            and self.policy.entity_key
            and self.policy.entity_key in q_tbl.schema.names
        ):
            for r in range(q_tbl.num_rows):
                if q_tbl[self.policy.entity_key][r].as_py() == entity_token:
                    row_ids_to_remove.append(str(q_tbl["_aegis_row_id"][r].as_py()))
                    if has_cid:
                        affected_class_ids.add(str(q_tbl["_aegis_class_id"][r].as_py()))

        if row_ids_to_remove:
            erased_count = len(row_ids_to_remove)
            self.adapter.delete_quarantined(row_ids_to_remove, batch_id=batch_id or "erasure")
            for cid in affected_class_ids:
                rem_tbl = self.adapter.read_quarantined(
                    QuarantineFilter(state="QUARANTINED", reason=None, class_ids=[cid])
                )
                if rem_tbl.num_rows == 0:
                    self.engine.quarantine_remove(cid)
            if self._ledger is not None:
                self._ledger.append_erasure(
                    batch_id=batch_id or "erasure",
                    policy_hash=self.engine.policy_hash(),
                    erasure_target=str(entity_token or batch_id),
                    erased_count=erased_count,
                    watermark=self.engine.watermark(),
                )

        return erased_count

    def purge_retention(self, retention_days: int | None = None) -> int:
        """Purge quarantine records older than retention_days (AEG-QUA-008)."""
        if not self._is_open or self.engine is None:
            raise RuntimeError("AegisGate must be opened before purging retention")

        if retention_days is None:
            retention_days = int(self.policy.raw.get("quarantine", {}).get("retention_days", 30))
        cutoff_dt = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(
            days=retention_days
        )
        cutoff_iso = cutoff_dt.isoformat()

        flt = QuarantineFilter(state="QUARANTINED", reason=None)
        q_tbl = self.adapter.read_quarantined(flt)
        if q_tbl.num_rows == 0:
            return 0

        row_ids_to_purge: list[str] = []
        affected_class_ids: set[str] = set()
        has_cid = "_aegis_class_id" in q_tbl.schema.names
        if "_aegis_quarantined_at" in q_tbl.schema.names:
            for r in range(q_tbl.num_rows):
                raw_ts = q_tbl["_aegis_quarantined_at"][r].as_py()
                is_expired = False
                if isinstance(raw_ts, datetime.datetime):
                    ts_utc = (
                        raw_ts.replace(tzinfo=datetime.timezone.utc)
                        if raw_ts.tzinfo is None
                        else raw_ts
                    )
                    is_expired = ts_utc <= cutoff_dt
                elif raw_ts is not None:
                    val = str(raw_ts).replace(" ", "T")
                    is_expired = bool(val and val <= cutoff_iso)
                if is_expired:
                    row_ids_to_purge.append(str(q_tbl["_aegis_row_id"][r].as_py()))
                    if has_cid:
                        affected_class_ids.add(str(q_tbl["_aegis_class_id"][r].as_py()))

        purged_count = len(row_ids_to_purge)
        if purged_count > 0:
            self.adapter.delete_quarantined(row_ids_to_purge, batch_id="retention_purge")
            for cid in affected_class_ids:
                rem_tbl = self.adapter.read_quarantined(
                    QuarantineFilter(state="QUARANTINED", reason=None, class_ids=[cid])
                )
                if rem_tbl.num_rows == 0:
                    self.engine.quarantine_remove(cid)
            if self._ledger is not None:
                self._ledger.append_erasure(
                    batch_id="retention_purge",
                    policy_hash=self.engine.policy_hash(),
                    erasure_target=f"older_than_{retention_days}_days",
                    erased_count=purged_count,
                    watermark=self.engine.watermark(),
                )

        return purged_count

"""AegisGate orchestration: admissions, recovery, degraded mode, and commits (Section 9.3)."""

from __future__ import annotations

import logging
import os
import re
import secrets
import threading
import warnings
from pathlib import Path
from typing import Any, Mapping, Optional

import pyarrow as pa

from aegis._core import Engine
from aegis.adapters.base import QuarantineFilter, StorageAdapter
from aegis.exceptions import (
    CapabilityNotSupportedError,
    CommitConflictError,
    CommitFailedError,
    EnforcementPointError,
    EnforcementPointWarning,
)
from aegis.models import AdmissionResult, BatchVerdict
from aegis.policy import Policy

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
    ) -> None:
        self.policy = policy
        self.adapter = adapter
        self.state_dir = Path(state_dir)
        self.spool_dir = Path(spool_dir) if spool_dir is not None else (self.state_dir / "spool")

        self._commit_lock = threading.Lock()
        self._is_open = False
        self._snapshotter: Any = None
        self._reconciler: Any = None
        self.engine: Optional[Engine] = None

    def __enter__(self) -> AegisGate:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def open(self) -> None:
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

        # 3. Cryptographic keys (AEG-PII-007, AEG-FLT-002)
        audit_key_env = os.environ.get("AEGIS_AUDIT_KEY")
        if audit_key_env:
            try:
                audit_key: Optional[bytes] = bytes.fromhex(audit_key_env)
            except ValueError:
                import base64

                audit_key = base64.b64decode(audit_key_env)
        else:
            audit_key = secrets.token_bytes(32)

        spool_key_env = os.environ.get("AEGIS_SPOOL_KEY")
        if spool_key_env:
            try:
                spool_key: Optional[bytes] = bytes.fromhex(spool_key_env)
            except ValueError:
                import base64

                spool_key = base64.b64decode(spool_key_env)
        else:
            spool_key = secrets.token_bytes(32)

        spool_key_id = os.environ.get("AEGIS_SPOOL_KEY_ID", "default")

        # 4. Instantiate Engine
        self.engine = Engine(
            self.policy.json_str,
            audit_key=audit_key,
            spool_key=spool_key,
            spool_key_id=spool_key_id,
        )

        # 5. Snapshot recovery or cold start (Section 12.3, LLR-SNP-003)
        snap_dir = self.state_dir / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        snap_path = snap_dir / f"{self.policy.table_name}.aegissnap"

        if snap_path.exists():
            hdr = self.engine.load_snapshot(str(snap_path))
            snap_wm = str(hdr["watermark"])
            if self.adapter.capabilities().change_feed:
                cols = self._all_policy_columns()
                for cs in self.adapter.stream_changes(snap_wm, cols):
                    self.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
        else:
            cols = self._all_policy_columns()
            wm, reader = self.adapter.open_snapshot(cols)
            self.engine.build_begin(wm)
            for batch in reader:
                if batch.num_rows > 0:
                    self.engine.build_feed(batch)
            self.engine.build_finish()

        # 6. Load Stage 1 bounds if enabled
        if self.policy.stage1_enabled and self.adapter.capabilities().stage1_bounds:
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

        # 7. Load Quarantine Index (LLR-REC-001)
        try:
            flt = QuarantineFilter(policy_hash=self.engine.policy_hash())
            q_tbl = self.adapter.read_quarantined(flt)
            if q_tbl.num_rows > 0:
                for b in q_tbl.to_batches():
                    self.engine.quarantine_load(b)
        except Exception as e:
            logger.debug("Quarantine load skipped or failed: %s", e)

        self._is_open = True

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

        if self.engine is not None:
            snap_dir = self.state_dir / "snapshots"
            snap_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            snap_path = snap_dir / f"{self.policy.table_name}.aegissnap"
            try:
                self.engine.write_snapshot(str(snap_path))
            except Exception as e:
                logger.warning("Failed to write final snapshot: %s", e)

        self.adapter.close()
        self._is_open = False

    def get_metrics(self) -> dict[str, float]:
        """Return engine and gate metrics."""
        if self.engine is not None:
            return self.engine.metrics()
        return {}

    def _all_policy_columns(self) -> list[str]:
        cols = [q["column"] for q in self.policy.quasi_identifiers]
        for ident in self.policy.identifiers:
            c = ident.get("column")
            if c and c not in cols:
                cols.append(c)
        for c in self.policy.operational_columns:
            if c not in cols:
                cols.append(c)
        for c in self.policy.sensitive_columns:
            if c not in cols:
                cols.append(c)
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
        """Evaluate and atomically commit or quarantine an incoming batch."""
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
        plan = self.engine.evaluate(batch, batch_id, batch_id_column=opts_batch_id_column)

        # 3. Spool plan.spooled rows (e.g. from memory pressure or degraded mode)
        if plan.spooled is not None and plan.spooled.num_rows > 0:
            self.engine.spool_write(
                str(self.spool_dir), plan.spooled, f"{batch_id}#spool", "MEMORY_PRESSURE"
            )

        # 4. Commit and apply under commit lock
        with self._commit_lock:
            self.engine.validate_plan(plan)
            expected_watermark = plan.base_watermark
            commit_res = None

            for attempt in range(1, 4):
                try:
                    metadata = {
                        "batch_id": batch_id,
                        "policy_hash": self.engine.policy_hash(),
                        "aegis_version": "0.1.0",
                    }
                    commit_res = self.adapter.commit(
                        plan.admitted,
                        plan.quarantined,
                        batch_id,
                        expected_watermark=expected_watermark,
                        metadata=metadata,
                    )
                    break
                except CommitConflictError:
                    if attempt == 3:
                        # Spool whole batch with ENGINE_FAULT per LLR-ORC-001
                        try:
                            self.engine.spool_write(
                                str(self.spool_dir), batch, batch_id, "ENGINE_FAULT"
                            )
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
                        if had_deletions:
                            plan = self.engine.evaluate(
                                batch, batch_id, batch_id_column=opts_batch_id_column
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
                    # Non-conflict error from storage: spool whole batch with ENGINE_FAULT
                    # (LLR-ORC-001)
                    try:
                        self.engine.spool_write(
                            str(self.spool_dir), batch, batch_id, "ENGINE_FAULT"
                        )
                    except Exception as spool_err:
                        raise CommitFailedError(
                            f"Storage commit failed and spooling also failed: {exc}"
                        ) from spool_err
                    return self._make_spooled_result(
                        batch_id, batch, plan.elapsed_seconds, expected_watermark
                    )

            assert commit_res is not None
            candidates = self.engine.apply(plan, commit_res.new_watermark)

        # 5. Outside lock notifications
        if self._reconciler is not None:
            self._reconciler.notify(candidates)
        if self._snapshotter is not None:
            self._snapshotter.notify(plan.counts.get("admitted", 0))

        # 6. Logging per Section 9.2 (no QI/PII literals!)
        logger.info(
            "table=%s batch_id=%s rows=%d admitted=%d quarantined=%d seconds=%.4f",
            self.policy.table_name,
            batch_id,
            batch.num_rows,
            plan.counts.get("admitted", 0),
            plan.counts.get("quarantined", 0),
            plan.elapsed_seconds,
        )

        return AdmissionResult(
            batch_id=batch_id,
            verdict=BatchVerdict(plan.verdict),
            total_records=batch.num_rows,
            admitted_count=plan.counts.get("admitted", 0),
            quarantined_count=plan.counts.get("quarantined", 0),
            spooled_count=plan.counts.get("spooled", 0),
            watermark=commit_res.new_watermark,
            row_verdicts=plan.row_verdicts,
            row_reasons=plan.row_reasons,
            counts=plan.counts,
            elapsed_seconds=plan.elapsed_seconds,
        )

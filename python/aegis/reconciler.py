"""Background reconciler thread and release orchestration per AEG-QUA-006 and LLR-REC-001..004."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import TYPE_CHECKING, Any, Optional, Sequence

import pyarrow as pa

from aegis.adapters.base import AUDIT_COLUMNS, QuarantineFilter
from aegis.exceptions import CommitConflictError, StalePolicyEpochError
from aegis.models import AdmissionResult, BatchVerdict

if TYPE_CHECKING:
    from aegis.gate import AegisGate

logger = logging.getLogger("aegis.reconciler")


def compute_release_batch_id(class_id: str, row_ids: Sequence[str]) -> str:
    """Compute deterministic release batch ID per LLR-REC-003 and AEG-CON-005.

    release-<first 24 hex of sha256(class_id + sorted row ids)>
    """
    sorted_ids = sorted(row_ids)
    h = hashlib.sha256()
    h.update(class_id.encode("utf-8"))
    for rid in sorted_ids:
        h.update(rid.encode("utf-8"))
    return f"release-{h.hexdigest()[:24]}"


def unpack_quarantined_table(
    q_tbl: pa.Table,
    target_schema: pa.Schema,
    *,
    keep_audit: bool = False,
) -> tuple[pa.RecordBatch, list[str]]:
    """Convert quarantined table (AUGMENTED or JSON_BLOB) into an evaluation RecordBatch.

    Returns (record_batch, list_of_row_ids).
    """
    row_ids: list[str] = (
        [str(r) for r in q_tbl["_aegis_row_id"].to_pylist()]
        if "_aegis_row_id" in q_tbl.schema.names
        else []
    )

    if "payload_json" in q_tbl.schema.names:
        # JSON_BLOB layout: unpack payload_json into target_schema fields
        col_names = [f.name for f in target_schema if f.name not in AUDIT_COLUMNS]
        payloads: list[dict[str, Any]] = [
            json.loads(p.as_py()) if p.as_py() is not None else {} for p in q_tbl["payload_json"]
        ]
        col_arrays = []
        for name in col_names:
            field = target_schema.field(name)
            vals = [row.get(name) for row in payloads]
            col_arrays.append(pa.array(vals, type=field.type))

        if keep_audit:
            # Re-attach audit columns present in q_tbl
            for f in q_tbl.schema:
                if f.name in AUDIT_COLUMNS:
                    col_names.append(f.name)
                    col_arrays.append(q_tbl[f.name].combine_chunks())

        batch = pa.RecordBatch.from_arrays(col_arrays, names=col_names)
        return batch, row_ids
    else:
        # AUGMENTED layout
        if keep_audit:
            batch = q_tbl.combine_chunks().to_batches()[0]
        else:
            non_audit_cols = [c for c in q_tbl.schema.names if c not in AUDIT_COLUMNS]
            clean_tbl = q_tbl.select(non_audit_cols)
            batch = clean_tbl.combine_chunks().to_batches()[0]
        return batch, row_ids


class Reconciler:
    """Manages periodic, candidate-notified, and synchronous quarantine reconciliation.

    Covers AEG-QUA-006, AEG-CON-005, AEG-CON-006, and LLR-REC-001..004.
    """

    def __init__(self, gate: AegisGate, *, period_seconds: float = 5.0) -> None:
        self.gate = gate
        self.period_seconds = max(0.1, period_seconds)
        self._pending_candidates: set[str] = set()
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start background reconciler thread."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="aegis-reconciler",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop background reconciler thread."""
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    def notify(self, candidates: Sequence[str]) -> None:
        """Notify the reconciler of candidate class IDs touched or quarantined."""
        if not candidates:
            return
        with self._lock:
            self._pending_candidates.update(candidates)
            self._wake_event.set()

    def reconcile_class(self, class_id: str) -> Optional[AdmissionResult]:
        """Evaluate and release quarantined rows for a single class.

        Follows LLR-REC-003: reads quarantined rows, strips audit fields,
        computes deterministic release batch ID, evaluates, and commits with released_row_ids.
        """
        assert self.gate.engine is not None

        flt = QuarantineFilter(
            policy_hash=self.gate.engine.policy_hash(),
            state="QUARANTINED",
            reason=None,
            class_ids=[class_id],
        )
        q_tbl = self.gate.adapter.read_quarantined(flt)
        if q_tbl.num_rows > 0 and "_aegis_reason" in q_tbl.column_names:
            import pyarrow.compute as pc

            mask = pc.is_in(q_tbl["_aegis_reason"], value_set=pa.array(["BELOW_K", "BELOW_L"]))
            q_tbl = q_tbl.filter(mask)
        if q_tbl.num_rows == 0:
            return None

        schema = self.gate.adapter.describe_schema()
        clean_batch, row_ids = unpack_quarantined_table(q_tbl, schema, keep_audit=False)
        if clean_batch.num_rows == 0 or not row_ids:
            return None

        rel_batch_id = compute_release_batch_id(class_id, row_ids)
        caps = self.gate.adapter.capabilities()

        # Full decision procedure (LLR-REC-004)
        plan = self.gate.engine.evaluate(
            clean_batch,
            rel_batch_id,
            batch_id_column=caps.batch_id_column,
            path="auto",
            release=True,
        )

        adm_cnt = plan.counts.get("admitted", 0)
        if adm_cnt == 0:
            logger.debug(
                "Class %s release evaluation did not admit any rows; staying quarantined",
                class_id,
            )
            return None

        # Admitted rows to release
        if adm_cnt == len(row_ids):
            released_row_ids = row_ids
        else:
            released_row_ids = [
                row_ids[i] for i, v in enumerate(plan.row_verdicts) if str(v) == "ADMITTED"
            ]

        # Commit and apply under _commit_lock
        commit_res = None
        with self.gate._commit_lock:
            expected_watermark = self.gate.engine.watermark()
            for attempt in range(4):
                try:
                    commit_res = self.gate.adapter.commit(
                        plan.admitted,
                        None,
                        rel_batch_id,
                        expected_watermark=expected_watermark,
                        metadata={
                            "release_class_id": class_id,
                            "release": "true",
                            "policy_hash": self.gate.engine.policy_hash(),
                            "policy_epoch": str(self.gate.policy.raw.get("epoch", 1)),
                        },
                        released_row_ids=released_row_ids,
                    )
                    break
                except StalePolicyEpochError:
                    self.gate.reload_policy()
                    return None
                except CommitConflictError:
                    if attempt == 3:
                        logger.warning(
                            "Commit conflict retries exhausted during release of class %s",
                            class_id,
                        )
                        return None
                    if self.gate.adapter.capabilities().change_feed:
                        cols = self.gate._all_policy_columns()
                        for cs in self.gate.adapter.stream_changes(
                            self.gate.engine.watermark(), cols
                        ):
                            self.gate.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
                    plan = self.gate.engine.evaluate(
                        clean_batch,
                        rel_batch_id,
                        batch_id_column=caps.batch_id_column,
                        path="auto",
                        release=True,
                    )
                    if plan.counts.get("admitted", 0) == 0:
                        return None
                    expected_watermark = self.gate.engine.watermark()

            assert commit_res is not None
            if not commit_res.already_committed:
                self.gate.engine.apply(plan, commit_res.new_watermark)
                if self.gate._ledger is not None:
                    self.gate._ledger.append_batch_decision(
                        batch_id=rel_batch_id,
                        policy_hash=self.gate.engine.policy_hash(),
                        watermark_before=expected_watermark,
                        watermark_after=commit_res.new_watermark,
                        counts=plan.counts,
                        reasons={},
                        quarantined_records=[],
                    )
            if adm_cnt >= len(row_ids):
                self.gate.engine.quarantine_remove(class_id)

        if not commit_res.already_committed and self.gate._snapshotter is not None:
            self.gate._snapshotter.notify(plan.counts.get("admitted", 0))

        logger.info(
            "table=%s batch_id=%s class_id=%s released_rows=%d watermark=%s",
            self.gate.policy.table_name,
            rel_batch_id,
            class_id,
            adm_cnt,
            commit_res.new_watermark,
        )

        return AdmissionResult(
            batch_id=rel_batch_id,
            verdict=BatchVerdict(plan.verdict),
            total_records=clean_batch.num_rows,
            admitted_count=adm_cnt,
            quarantined_count=plan.counts.get("quarantined", 0),
            spooled_count=plan.counts.get("spooled", 0),
            watermark=commit_res.new_watermark,
            row_verdicts=plan.row_verdicts,
            row_reasons=plan.row_reasons,
            counts=plan.counts,
            elapsed_seconds=plan.elapsed_seconds,
        )

    def reconcile(self, candidates: Sequence[str] | None = None) -> list[AdmissionResult]:
        """Check release condition for candidate classes and release them."""
        if self.gate.engine is None:
            return []

        cand_list = list(candidates) if candidates is not None else None
        ready_class_ids = self.gate.engine.release_ready(cand_list)
        if not ready_class_ids:
            return []

        results: list[AdmissionResult] = []
        for cid in ready_class_ids:
            try:
                res = self.reconcile_class(cid)
                if res is not None:
                    results.append(res)
            except Exception as e:
                logger.warning("Error reconciling class %s: %s", cid, e)

        return results

    def _run(self) -> None:
        """Background thread loop waking on notify or period timer."""
        while not self._stop_event.is_set():
            self._wake_event.wait(timeout=self.period_seconds)
            if self._stop_event.is_set():
                break

            self._wake_event.clear()
            with self._lock:
                candidates = list(self._pending_candidates)
                self._pending_candidates.clear()

            try:
                self.reconcile(candidates if candidates else None)
            except Exception as e:
                logger.warning("Unhandled error in reconciler loop: %s", e)

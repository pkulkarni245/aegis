"""Non-atomic two-phase storage adapter implementing AEG-ADP-002."""

from __future__ import annotations

import json
import logging
from typing import Callable, Iterator, Mapping, Optional, Sequence

import pyarrow as pa

from aegis.adapters.base import (
    AUDIT_COLUMNS,
    Capabilities,
    ChangeSet,
    CommitResult,
    EnforcementReport,
    QuarantineFilter,
    Stage1Bounds,
    StorageAdapter,
)
from aegis.exceptions import CommitConflictError

logger = logging.getLogger("aegis.adapters.two_phase")


class TwoPhaseAdapter(StorageAdapter):
    """Storage adapter with atomic_multi_table=False implementing two-phase commit (AEG-ADP-002).

    Quarantine is written first (idempotent by batch_id), followed by the protected table
    with batch_id in commit metadata. Partial outcomes from crashes/faults between the two writes
    are resolved on retry by checking for the batch_id.
    """

    def __init__(
        self,
        schema: Optional[pa.Schema] = None,
        *,
        quarantine_mode: str = "AUGMENTED",
    ) -> None:
        self._schema = schema
        self._quarantine_mode = quarantine_mode
        self._table: Optional[pa.Table] = None
        self._quarantine_table: Optional[pa.Table] = None
        self._version = 0
        self._quarantined_batch_ids: set[str] = set()
        self._committed_batches: dict[str, tuple[str, int, int]] = {}
        self._change_history: list[ChangeSet] = []

        # Fault injection hooks
        self.pre_quarantine_hook: Optional[Callable[[str], None]] = None
        self.post_quarantine_hook: Optional[Callable[[str], None]] = None
        self.pre_table_hook: Optional[Callable[[str], None]] = None
        self.post_table_hook: Optional[Callable[[str], None]] = None

    def capabilities(self) -> Capabilities:
        return Capabilities(
            atomic_multi_table=False,
            change_feed=True,
            stage1_bounds=True,
            deletes=False,
            permission_check=False,
            row_counts=True,
            batch_id_column=True,
        )

    def describe_schema(self) -> pa.Schema:
        if self._schema is not None:
            return self._schema
        if self._table is not None:
            return self._table.schema
        return pa.schema([])

    def current_watermark(self) -> str:
        return str(self._version)

    def sample(self, rows: int, seed: int) -> pa.Table:
        if self._table is None or self._table.num_rows == 0:
            return pa.Table.from_batches([], schema=self.describe_schema())
        if self._table.num_rows <= rows:
            return self._table
        import random

        rng = random.Random(seed)
        indices = rng.sample(range(self._table.num_rows), rows)
        return self._table.take(indices)

    def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]:
        wm = self.current_watermark()
        if self._table is None or self._table.num_rows == 0:
            schema = self.describe_schema()
            cols = [c for c in columns if c in schema.names]
            sub_schema = pa.schema([schema.field(c) for c in cols])
            reader = pa.RecordBatchReader.from_batches(sub_schema, [])
            return wm, reader

        cols = [c for c in columns if c in self._table.column_names]
        sub_table = self._table.select(cols)
        reader = pa.RecordBatchReader.from_batches(sub_table.schema, sub_table.to_batches())
        return wm, reader

    def stream_changes(self, from_watermark: str, columns: Sequence[str]) -> Iterator[ChangeSet]:
        from_v = int(from_watermark) if from_watermark else 0
        for cs in self._change_history:
            if int(cs.watermark) > from_v:
                ins = cs.inserted
                if ins is not None and columns:
                    cols = [c for c in columns if c in ins.schema.names]
                    ins = ins.select(cols)
                yield ChangeSet(
                    watermark=cs.watermark,
                    inserted=ins,
                    deleted=None,
                    foreign=cs.foreign,
                )

    def connect(self) -> None:
        pass

    def stage1_bounds(self, columns: Sequence[str]) -> Stage1Bounds:
        empty_schema = pa.schema(
            [
                pa.field("clique_index", pa.int32()),
                pa.field("unit_index", pa.int32()),
                pa.field("morton_min", pa.uint64()),
                pa.field("morton_max", pa.uint64()),
                pa.field("row_count", pa.int64()),
            ]
        )
        return Stage1Bounds(
            watermark=self.current_watermark(),
            table=pa.Table.from_batches([], schema=empty_schema),
            coverage_ok=True,
        )

    def check_enforcement(self) -> EnforcementReport:
        return EnforcementReport(
            scope="two_phase",
            foreign_writers_detected=False,
            details={"notes": "Non-atomic two-phase memory adapter"},
        )

    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
        return self.read_quarantine(flt)

    def read_quarantine(self, filter_: Optional[QuarantineFilter] = None) -> pa.Table:
        if self._quarantine_table is None or self._quarantine_table.num_rows == 0:
            audit_fields = [
                pa.field("_aegis_row_id", pa.string()),
                pa.field("_aegis_batch_id", pa.string()),
                pa.field("_aegis_policy_hash", pa.string()),
                pa.field("_aegis_reason", pa.string()),
                pa.field("_aegis_quarantined_at", pa.timestamp("us", tz="UTC")),
                pa.field("_aegis_class_id", pa.int64()),
                pa.field("_aegis_state", pa.string()),
                pa.field("_aegis_released_at", pa.timestamp("us", tz="UTC")),
                pa.field("_aegis_release_batch_id", pa.string()),
            ]
            if self._quarantine_mode == "JSON_BLOB":
                audit_fields.append(pa.field("payload_json", pa.string()))
                return pa.Table.from_batches([], schema=pa.schema(audit_fields))
            schema = self.describe_schema()
            return pa.Table.from_batches([], schema=pa.schema(audit_fields + list(schema)))

        tbl = self._quarantine_table
        if filter_ is not None and filter_.state is not None:
            import pyarrow.compute as pc

            mask = pc.equal(tbl["_aegis_state"], filter_.state)
            tbl = tbl.filter(mask)
        return tbl

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        # Step 1: Idempotency check for fully committed batches
        if batch_id in self._committed_batches:
            stored_wm, adm_cnt, q_cnt = self._committed_batches[batch_id]
            return CommitResult(
                new_watermark=stored_wm,
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=0,
                already_committed=True,
            )

        # Step 2: Conflict check against watermark
        current_wm = self.current_watermark()
        if expected_watermark != current_wm:
            raise CommitConflictError(
                f"Watermark mismatch: expected '{expected_watermark}', current '{current_wm}'"
            )

        # Hook: Pre-quarantine
        if self.pre_quarantine_hook is not None:
            self.pre_quarantine_hook(batch_id)

        # Step 3: Phase 1 - Write quarantine first (idempotent by batch_id per AEG-ADP-002)
        q_rows_written = 0
        if batch_id not in self._quarantined_batch_ids:
            if quarantined is not None and quarantined.num_rows > 0:
                q_batch = quarantined
                if self._quarantine_mode == "JSON_BLOB":
                    q_batch = self._convert_to_json_blob(q_batch)
                if self._quarantine_table is None or self._quarantine_table.num_rows == 0:
                    self._quarantine_table = pa.Table.from_batches([q_batch])
                else:
                    self._quarantine_table = pa.concat_tables(
                        [self._quarantine_table, pa.Table.from_batches([q_batch])],
                        promote_options="default",
                    )
                q_rows_written = quarantined.num_rows
            self._quarantined_batch_ids.add(batch_id)

        # Hook: Post-quarantine (fault injection point between Phase 1 and Phase 2)
        if self.post_quarantine_hook is not None:
            self.post_quarantine_hook(batch_id)

        # Hook: Pre-table
        if self.pre_table_hook is not None:
            self.pre_table_hook(batch_id)

        # Step 4: Phase 2 - Write protected table with batch_id in metadata
        adm_rows_written = 0
        if admitted is not None and admitted.num_rows > 0:
            adm_batch = admitted
            if "_aegis_batch_id" not in adm_batch.schema.names:
                batch_id_arr = pa.array([batch_id] * adm_batch.num_rows, type=pa.string())
                adm_batch = adm_batch.append_column(
                    pa.field("_aegis_batch_id", pa.string(), nullable=False),
                    batch_id_arr,
                )
            if self._table is None or self._table.num_rows == 0:
                self._table = pa.Table.from_batches([adm_batch])
                self._schema = self._table.schema
            else:
                self._table = pa.concat_tables(
                    [self._table, pa.Table.from_batches([adm_batch])],
                    promote_options="default",
                )
            adm_rows_written = admitted.num_rows
        else:
            adm_batch = None

        # Hook: Post-table
        if self.post_table_hook is not None:
            self.post_table_hook(batch_id)

        # Step 5: Advance watermark and record committed batch
        self._version += 1
        new_wm = str(self._version)
        self._committed_batches[batch_id] = (new_wm, adm_rows_written, q_rows_written)

        if adm_batch is not None:
            self._change_history.append(
                ChangeSet(watermark=new_wm, inserted=adm_batch, deleted=None, foreign=False)
            )

        return CommitResult(
            new_watermark=new_wm,
            admitted_rows=adm_rows_written,
            quarantined_rows=q_rows_written,
            released_rows=0,
            already_committed=False,
        )

    def _convert_to_json_blob(self, quarantined_batch: pa.RecordBatch) -> pa.RecordBatch:
        audit_fields = [f for f in quarantined_batch.schema if f.name in AUDIT_COLUMNS]
        non_audit_cols = [c for c in quarantined_batch.schema.names if c not in AUDIT_COLUMNS]
        payload_strings = []
        for r in range(quarantined_batch.num_rows):
            row_dict = {col: quarantined_batch.column(col)[r].as_py() for col in non_audit_cols}
            payload_strings.append(json.dumps(row_dict))

        fields = list(audit_fields)
        fields.append(pa.field("payload_json", pa.string(), nullable=False))
        arrays = [quarantined_batch.column(f.name) for f in audit_fields]
        arrays.append(pa.array(payload_strings, type=pa.string()))
        return pa.RecordBatch.from_arrays(arrays, schema=pa.schema(fields))

    def close(self) -> None:
        pass

    def delete_quarantined(self, row_ids: Sequence[str], batch_id: str = "erasure") -> int:
        if self._quarantine_table is None or self._quarantine_table.num_rows == 0 or not row_ids:
            return 0
        target_set = {str(r) for r in row_ids}
        rids = self._quarantine_table["_aegis_row_id"].to_pylist()
        keep_indices = [i for i, r in enumerate(rids) if str(r) not in target_set]
        removed = self._quarantine_table.num_rows - len(keep_indices)
        if removed > 0:
            self._quarantine_table = (
                self._quarantine_table.take(keep_indices)
                if keep_indices
                else self._quarantine_table.slice(0, 0)
            )
        return int(removed)

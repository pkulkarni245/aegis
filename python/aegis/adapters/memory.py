"""MemoryAdapter: In-memory pure Arrow storage adapter per Section 10.2 (AEG-ADP-010)."""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping, Optional, Sequence

import pyarrow as pa
import pyarrow.compute as pc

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
from aegis.exceptions import CapabilityNotSupportedError, CommitConflictError, StalePolicyEpochError


class MemoryAdapter(StorageAdapter):
    """Holds protected table, quarantine table, and batch registry in memory."""

    def __init__(
        self,
        schema: Optional[pa.Schema] = None,
        *,
        initial_table: Optional[pa.Table] = None,
        quarantine_mode: str = "AUGMENTED",
    ) -> None:
        self._quarantine_mode = quarantine_mode.upper()
        self._connected = True
        self._version = 0

        if initial_table is not None:
            self._schema = initial_table.schema
            self._table = initial_table
        elif schema is not None:
            self._schema = schema
            self._table = pa.Table.from_batches([], schema=schema)
        else:
            self._schema = None
            self._table = None

        self._quarantine_table: Optional[pa.Table] = None
        # batch_id -> (watermark, admitted_rows, quarantined_rows, set_of_released_row_ids)
        self._batches: dict[str, tuple[str, int, int, set[str]]] = {}
        self._changes: list[ChangeSet] = []
        self._bounds_history: list[tuple[str, pa.RecordBatch]] = []
        self._commit_metadata: dict[str, Mapping[str, str]] = {}
        self._active_policy_hash: Optional[str] = None
        self._active_policy_epoch: int = 1

    @property
    def current_table(self) -> Optional[pa.Table]:
        """Current protected table."""
        return self._table

    @property
    def quarantined_table(self) -> Optional[pa.Table]:
        """Current quarantine table."""
        return self._quarantine_table

    def get_commit_metadata(self, batch_id: str) -> Mapping[str, str]:
        """Return engine-native commit metadata for batch_id per AEG-ENF-002."""
        return self._commit_metadata.get(batch_id, {})

    def connect(self) -> None:
        self._connected = True

    def close(self) -> None:
        self._connected = False

    def capabilities(self) -> Capabilities:
        return Capabilities(
            atomic_multi_table=True,
            change_feed=True,
            stage1_bounds=True,
            deletes=True,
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
            empty_schema = self.describe_schema()
            return pa.Table.from_batches([], schema=empty_schema)
        if self._table.num_rows <= rows:
            return self._table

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

    def _convert_to_json_blob(self, quarantined_batch: pa.RecordBatch) -> pa.RecordBatch:
        """Convert AUGMENTED layout batch to JSON_BLOB layout (LLR-DDB-008, AEG-QUA-002)."""
        audit_fields = [f for f in quarantined_batch.schema if f.name in AUDIT_COLUMNS]
        non_audit_cols = [c for c in quarantined_batch.schema.names if c not in AUDIT_COLUMNS]

        payload_strings = []
        for r in range(quarantined_batch.num_rows):
            row_dict = {}
            for col_name in non_audit_cols:
                val = quarantined_batch.column(col_name)[r].as_py()
                row_dict[col_name] = val
            payload_strings.append(json.dumps(row_dict))

        fields = list(audit_fields)
        fields.append(pa.field("payload_json", pa.string(), nullable=False))

        arrays = [quarantined_batch.column(f.name) for f in audit_fields]
        arrays.append(pa.array(payload_strings, type=pa.string()))

        return pa.RecordBatch.from_arrays(arrays, schema=pa.schema(fields))

    def _apply_release_marking(self, released_row_ids: Sequence[str], batch_id: str) -> int:
        if self._quarantine_table is None or self._quarantine_table.num_rows == 0:
            return 0
        if not released_row_ids:
            return 0

        rel_set = set(released_row_ids)
        row_id_arr = self._quarantine_table["_aegis_row_id"].to_pylist()
        state_arr = self._quarantine_table["_aegis_state"].to_pylist()
        rel_batch_arr = self._quarantine_table["_aegis_release_batch_id"].to_pylist()

        now_dt = datetime.now(timezone.utc)
        updated_count = 0
        new_states = []
        new_rel_batches = []
        new_rel_times = []
        has_vault = "_aegis_raw_vault" in self._quarantine_table.column_names
        existing_vaults = (
            self._quarantine_table["_aegis_raw_vault"].to_pylist() if has_vault else []
        )
        new_vaults: list[Optional[str]] = []

        existing_rel_times = self._quarantine_table["_aegis_released_at"].to_pylist()

        for idx, rid in enumerate(row_id_arr):
            if rid in rel_set and state_arr[idx] != "RELEASED":
                new_states.append("RELEASED")
                new_rel_batches.append(batch_id)
                new_rel_times.append(now_dt)
                if has_vault:
                    new_vaults.append(None)  # Cryptographically shred vault on release
                updated_count += 1
            else:
                new_states.append(state_arr[idx])
                new_rel_batches.append(rel_batch_arr[idx])
                new_rel_times.append(existing_rel_times[idx])
                if has_vault:
                    new_vaults.append(existing_vaults[idx])

        # Replace columns in quarantine table
        new_cols = []
        for name in self._quarantine_table.column_names:
            if name == "_aegis_state":
                new_cols.append(pa.array(new_states, type=pa.string()))
            elif name == "_aegis_release_batch_id":
                new_cols.append(pa.array(new_rel_batches, type=pa.string()))
            elif name == "_aegis_released_at":
                new_cols.append(pa.array(new_rel_times, type=pa.timestamp("us", tz="UTC")))
            elif name == "_aegis_raw_vault":
                new_cols.append(pa.array(new_vaults, type=pa.string()))
            else:
                new_cols.append(self._quarantine_table[name])

        self._quarantine_table = pa.Table.from_arrays(
            new_cols, schema=self._quarantine_table.schema
        )
        return updated_count

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        # 1. Idempotency check per LLR-ADP-001
        if batch_id in self._batches:
            stored_wm, adm_cnt, q_cnt, applied_releases = self._batches[batch_id]
            rel_cnt = 0
            if released_row_ids:
                new_releases = [r for r in released_row_ids if r not in applied_releases]
                if new_releases:
                    rel_cnt = self._apply_release_marking(new_releases, batch_id)
                    applied_releases.update(new_releases)
            return CommitResult(
                new_watermark=stored_wm,
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=rel_cnt,
                already_committed=True,
            )

        # 2. Conflict & policy epoch CAS check
        current_wm = self.current_watermark()
        if expected_watermark != current_wm:
            raise CommitConflictError(
                f"Watermark mismatch: expected '{expected_watermark}', current '{current_wm}'"
            )
        req_hash = metadata.get("policy_hash")
        if (
            self._active_policy_hash is not None
            and req_hash is not None
            and req_hash != self._active_policy_hash
        ):
            raise StalePolicyEpochError(
                f"Policy hash mismatch: replica '{req_hash}' != active '{self._active_policy_hash}'"
            )

        admitted_rows = admitted.num_rows if admitted is not None else 0
        quarantined_rows = quarantined.num_rows if quarantined is not None else 0

        # 3. Process admitted rows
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
                new_batch_tbl = pa.Table.from_batches([adm_batch])
                self._table = pa.concat_tables(
                    [self._table, new_batch_tbl], promote_options="default"
                )

            self._bounds_history.append((batch_id, adm_batch))
        else:
            adm_batch = None

        # 4. Process quarantined rows
        if quarantined is not None and quarantined.num_rows > 0:
            q_batch = quarantined
            if self._quarantine_mode == "JSON_BLOB":
                q_batch = self._convert_to_json_blob(q_batch)

            if self._quarantine_table is None or self._quarantine_table.num_rows == 0:
                self._quarantine_table = pa.Table.from_batches([q_batch])
            else:
                new_q_tbl = pa.Table.from_batches([q_batch])
                self._quarantine_table = pa.concat_tables(
                    [self._quarantine_table, new_q_tbl], promote_options="default"
                )

        # 5. Process released_row_ids
        released_rows = 0
        applied_set: set[str] = set()
        if released_row_ids:
            released_rows = self._apply_release_marking(released_row_ids, batch_id)
            applied_set.update(released_row_ids)

        # 6. Increment version and record change set
        self._version += 1
        new_wm = self.current_watermark()

        change = ChangeSet(watermark=new_wm, inserted=adm_batch, deleted=None, foreign=False)
        self._changes.append(change)

        self._batches[batch_id] = (new_wm, admitted_rows, quarantined_rows, applied_set)
        self._commit_metadata[batch_id] = dict(metadata)

        return CommitResult(
            new_watermark=new_wm,
            admitted_rows=admitted_rows,
            quarantined_rows=quarantined_rows,
            released_rows=released_rows,
            already_committed=False,
        )

    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
        if self._quarantine_table is None or self._quarantine_table.num_rows == 0:
            if self._quarantine_table is not None:
                return self._quarantine_table
            return pa.Table.from_pylist([])

        tbl = self._quarantine_table
        mask = None
        if flt.policy_hash is not None:
            mask = pc.equal(tbl["_aegis_policy_hash"], flt.policy_hash)
        if flt.state is not None:
            cond = pc.equal(tbl["_aegis_state"], flt.state)
            mask = pc.and_(mask, cond) if mask is not None else cond
        if flt.reason is not None:
            cond = pc.equal(tbl["_aegis_reason"], flt.reason)
            mask = pc.and_(mask, cond) if mask is not None else cond
        if flt.class_ids is not None:
            class_id_set = pa.array(list(flt.class_ids), type=pa.string())
            cond = pc.is_in(tbl["_aegis_class_id"], value_set=class_id_set)
            mask = pc.and_(mask, cond) if mask is not None else cond

        filtered = tbl.filter(mask) if mask is not None else tbl
        if flt.limit is not None:
            filtered = filtered.slice(0, flt.limit)
        return filtered

    def delete_quarantined(self, row_ids: Sequence[str], batch_id: str = "erasure") -> int:
        if self._quarantine_table is None or self._quarantine_table.num_rows == 0 or not row_ids:
            return 0
        target_set = {str(r) for r in row_ids}
        rids = self._quarantine_table["_aegis_row_id"].to_pylist()
        keep_indices = [i for i, r in enumerate(rids) if str(r) not in target_set]
        removed = self._quarantine_table.num_rows - len(keep_indices)
        if removed > 0:
            if keep_indices:
                self._quarantine_table = self._quarantine_table.take(keep_indices)
            else:
                self._quarantine_table = self._quarantine_table.slice(0, 0)
        return int(removed)

    def stream_changes(self, since: str, columns: Sequence[str]) -> Iterator[ChangeSet]:
        since_ver = int(since) if since.isdigit() else -1
        for change in self._changes:
            change_ver = int(change.watermark) if change.watermark.isdigit() else 0
            if change_ver > since_ver:
                ins = change.inserted
                if ins is not None and columns:
                    cols = [c for c in columns if c in ins.schema.names]
                    if cols:
                        ins = ins.select(cols)
                    else:
                        ins = None

                delt = change.deleted
                if delt is not None and columns:
                    cols = [c for c in columns if c in delt.schema.names]
                    if cols:
                        delt = delt.select(cols)
                    else:
                        delt = None

                yield ChangeSet(
                    watermark=change.watermark,
                    inserted=ins,
                    deleted=delt,
                    foreign=change.foreign,
                )

    def stage1_bounds(self, columns: Sequence[str]) -> Stage1Bounds:
        unit_ids: list[str] = []
        row_counts: list[int] = []
        col_mins: dict[str, list[Any]] = {col: [] for col in columns}
        col_maxs: dict[str, list[Any]] = {col: [] for col in columns}

        for unit_id, batch in self._bounds_history:
            unit_ids.append(unit_id)
            row_counts.append(batch.num_rows)
            for col in columns:
                if col in batch.schema.names:
                    arr = batch.column(col)
                    mn = pc.min(arr).as_py()
                    mx = pc.max(arr).as_py()
                    col_mins[col].append(mn)
                    col_maxs[col].append(mx)
                else:
                    col_mins[col].append(None)
                    col_maxs[col].append(None)

        fields = [
            pa.field("unit_id", pa.string()),
            pa.field("row_count", pa.int64()),
        ]
        arrays: list[pa.Array] = [
            pa.array(unit_ids, type=pa.string()),
            pa.array(row_counts, type=pa.int64()),
        ]

        for col in columns:
            col_type = (
                self._schema.field(col).type
                if (self._schema and col in self._schema.names)
                else pa.float64()
            )
            fields.append(pa.field(f"{col}__min", col_type))
            fields.append(pa.field(f"{col}__max", col_type))
            arrays.append(pa.array(col_mins[col], type=col_type))
            arrays.append(pa.array(col_maxs[col], type=col_type))

        tbl = pa.Table.from_arrays(arrays, schema=pa.schema(fields))
        return Stage1Bounds(watermark=self.current_watermark(), table=tbl, coverage_ok=True)

    def delete(self, rows: pa.Table, batch_id: str) -> CommitResult:
        if self._table is None or self._table.num_rows == 0:
            return CommitResult(
                new_watermark=self.current_watermark(),
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=0,
                already_committed=False,
            )

        self._version += 1
        new_wm = self.current_watermark()
        batches = rows.to_batches()
        del_batch = batches[0] if batches else None
        change = ChangeSet(watermark=new_wm, inserted=None, deleted=del_batch, foreign=False)
        self._changes.append(change)

        if self._table is not None and self._table.num_rows > 0:
            qi_cols = [
                f.name
                for f in rows.schema
                if f.name not in AUDIT_COLUMNS and f.name in self._table.column_names
            ]
            to_del_list = [tuple(rows[c][r].as_py() for c in qi_cols) for r in range(rows.num_rows)]
            keep_indices = []
            for r in range(self._table.num_rows):
                k = tuple(self._table[c][r].as_py() for c in qi_cols)
                if k in to_del_list:
                    to_del_list.remove(k)
                else:
                    keep_indices.append(r)

            if len(keep_indices) < self._table.num_rows:
                self._table = (
                    self._table.take(keep_indices) if keep_indices else self._table.slice(0, 0)
                )

        return CommitResult(
            new_watermark=new_wm,
            admitted_rows=0,
            quarantined_rows=0,
            released_rows=0,
            already_committed=False,
        )

    def check_enforcement(self) -> EnforcementReport:
        # permission_check is False on MemoryAdapter per Section 10.2
        raise CapabilityNotSupportedError("permission_check capability is not supported")

    def read_new_rows(self, since_value: object, column: str) -> pa.Table:
        """Read newly arrived rows where column > since_value for Mode M5 (AEG-MODE-005)."""
        if self._table is None or self._table.num_rows == 0:
            return pa.Table.from_batches([], schema=self._schema)
        if column not in self._table.schema.names:
            return self._table

        if since_value is None or since_value == 0:
            return self._table

        col_vals = self._table[column].to_pylist()
        keep = [i for i, v in enumerate(col_vals) if v is not None and v > since_value]
        if not keep:
            return self._table.slice(0, 0)
        return self._table.take(keep)

    def active_policy_metadata(self) -> tuple[Optional[str], int]:
        return self._active_policy_hash, self._active_policy_epoch

    def set_active_policy_metadata(self, policy_hash: str, epoch: int) -> None:
        self._active_policy_hash = policy_hash
        self._active_policy_epoch = int(epoch)

    def replace_protected_table(
        self,
        new_table: pa.Table,
        policy_hash: str,
        epoch: int,
        batch_id: str,
    ) -> str:
        self._table = new_table
        self._schema = new_table.schema
        self._active_policy_hash = policy_hash
        self._active_policy_epoch = int(epoch)
        self._version += 1
        wm = self.current_watermark()
        self._batches[batch_id] = (wm, new_table.num_rows, 0, set())
        self._commit_metadata[batch_id] = {
            "policy_hash": policy_hash,
            "epoch": str(epoch),
            "migration": "true",
        }
        return wm

    def update_quarantine_rows(
        self,
        updated_batch: pa.RecordBatch,
        new_policy_hash: str,
        batch_id: str,
    ) -> int:
        if self._quarantine_table is None or updated_batch.num_rows == 0:
            return 0
        upd_by_id: dict[str, int] = {}
        upd_rids = updated_batch["_aegis_row_id"].to_pylist()
        for idx, rid in enumerate(upd_rids):
            upd_by_id[str(rid)] = idx

        q_tbl = self._quarantine_table
        existing_rids = [str(r) for r in q_tbl["_aegis_row_id"].to_pylist()]
        keep_indices = [i for i, r in enumerate(existing_rids) if r not in upd_by_id]
        kept = (
            q_tbl.take(keep_indices)
            if keep_indices
            else pa.Table.from_batches([], schema=q_tbl.schema)
        )
        upd_tbl = pa.Table.from_batches([updated_batch])
        self._quarantine_table = pa.concat_tables([kept, upd_tbl], promote_options="default")
        return int(updated_batch.num_rows)

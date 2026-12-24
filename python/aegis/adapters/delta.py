"""Delta Lake storage adapter implementing AEG-ADP-020."""

from __future__ import annotations

import json
import logging
import os
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Mapping, Optional, Sequence

import pyarrow as pa
import pyarrow.parquet as pq
from deltalake import CommitProperties, DeltaTable, write_deltalake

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
from aegis.exceptions import CommitConflictError, StalePolicyEpochError

logger = logging.getLogger("aegis.adapters.delta")


class DeltaAdapter(StorageAdapter):
    """Storage adapter for Delta Lake tables (AEG-ADP-020).

    Implements:
    - Version-based watermarks
    - Metadata carrying Aegis fields (_aegis_batch_id, etc.)
    - Non-atomic two-phase commits (quarantine first, then protected table)
    - stream_changes replaying add/remove actions reading only QI columns
    - Stage 1 bounds from transaction log add.stats
    - Quarantine store in a separate Delta table location
    """

    def __init__(
        self,
        table_uri: str,
        quarantine_uri: Optional[str] = None,
        *,
        schema: Optional[pa.Schema] = None,
        quarantine_mode: str = "AUGMENTED",
        storage_options: Optional[dict[str, str]] = None,
    ) -> None:
        self._table_uri = table_uri
        self._quarantine_uri = (
            quarantine_uri if quarantine_uri is not None else f"{table_uri}_quarantine"
        )
        self._schema = schema
        self._quarantine_mode = quarantine_mode
        self._storage_options = storage_options or {}
        self._connected = False
        self._table: Optional[DeltaTable] = None
        self._quarantine_table: Optional[DeltaTable] = None
        self._committed_batch_ids: set[str] = set()
        self._active_policy_hash: Optional[str] = None
        self._active_policy_epoch: int = 1

    def connect(self) -> None:
        self._connected = True
        self._refresh_tables()

    def close(self) -> None:
        self._connected = False
        self._table = None
        self._quarantine_table = None

    def _refresh_tables(self) -> None:
        try:
            if DeltaTable.is_deltatable(self._table_uri, storage_options=self._storage_options):
                self._table = DeltaTable(self._table_uri, storage_options=self._storage_options)
                try:
                    hist = list(self._table.history(limit=1))
                    if hist:
                        meta = hist[0]
                        if "policy_hash" in meta and meta["policy_hash"] is not None:
                            self._active_policy_hash = str(meta["policy_hash"])
                        if "policy_epoch" in meta and meta["policy_epoch"] is not None:
                            self._active_policy_epoch = int(meta["policy_epoch"])
                except Exception:
                    pass
            else:
                self._table = None
        except Exception:
            self._table = None

        try:
            if DeltaTable.is_deltatable(
                self._quarantine_uri, storage_options=self._storage_options
            ):
                self._quarantine_table = DeltaTable(
                    self._quarantine_uri, storage_options=self._storage_options
                )
            else:
                self._quarantine_table = None
        except Exception:
            self._quarantine_table = None

    def capabilities(self) -> Capabilities:
        return Capabilities(
            atomic_multi_table=False,
            change_feed=True,
            stage1_bounds=True,
            deletes=True,
            permission_check=True,
            row_counts=True,
            batch_id_column=False,
        )

    def describe_schema(self) -> pa.Schema:
        if self._table is not None:
            return pa.schema(self._table.schema())
        if self._schema is not None:
            return self._schema
        return pa.schema([])

    def current_watermark(self) -> str:
        if self._table is not None:
            return str(self._table.version())
        return "0"

    def sample(self, rows: int, seed: int) -> pa.Table:
        if self._table is None:
            return pa.Table.from_batches([], schema=self.describe_schema())
        tbl = self._table.to_pyarrow_table()
        if tbl.num_rows == 0:
            return tbl
        if tbl.num_rows <= rows:
            return tbl
        rng = random.Random(seed)
        indices = rng.sample(range(tbl.num_rows), rows)
        return tbl.take(indices)

    def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]:
        wm = self.current_watermark()
        if self._table is None or int(wm) < 0:
            schema = self.describe_schema()
            sub_cols = [c for c in columns if c in schema.names] if columns else list(schema.names)
            sub_schema = pa.schema([schema.field(c) for c in sub_cols])
            reader = pa.RecordBatchReader.from_batches(sub_schema, [])
            return wm, reader

        # Pin table to this exact version and stream batches without O(N) full RAM materialization
        pinned_table = DeltaTable(
            self._table_uri,
            version=int(wm),
            storage_options=self._storage_options,
        )
        schema = pa.schema(pinned_table.schema())
        sub_cols = [c for c in columns if c in schema.names] if columns else list(schema.names)
        sub_schema = pa.schema([schema.field(c) for c in sub_cols])
        ds = pinned_table.to_pyarrow_dataset()
        scanner = ds.scanner(columns=sub_cols if sub_cols else None, batch_size=65536)
        reader = pa.RecordBatchReader.from_batches(sub_schema, scanner.to_batches())
        return wm, reader

    def _ensure_tables_initialized(self) -> None:
        if self._table is None:
            schema = self.describe_schema()
            empty_tbl = pa.Table.from_batches([], schema=schema)
            write_deltalake(
                self._table_uri,
                empty_tbl,
                mode="error",
                storage_options=self._storage_options,
                commit_properties=CommitProperties(custom_metadata={"_aegis_batch_id": "__init__"}),
            )
            self._table = DeltaTable(self._table_uri, storage_options=self._storage_options)

    def _is_batch_committed(self, batch_id: str) -> bool:
        if batch_id in self._committed_batch_ids:
            return True
        if self._table is not None:
            try:
                for entry in self._table.history():
                    if entry.get("_aegis_batch_id") == batch_id:
                        self._committed_batch_ids.add(batch_id)
                        return True
            except Exception:
                pass
        return False

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        self._refresh_tables()
        curr_wm = self.current_watermark()
        if expected_watermark != curr_wm:
            raise CommitConflictError(
                f"Watermark mismatch: expected {expected_watermark}, current {curr_wm}"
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

        # Check idempotent replay
        if self._is_batch_committed(batch_id):
            return CommitResult(
                new_watermark=curr_wm,
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=0,
                already_committed=True,
            )

        n_quarantined = 0
        n_admitted = 0
        n_released = 0

        # Phase 1: Quarantine writes & release marking
        if quarantined is not None and quarantined.num_rows > 0:
            n_quarantined = quarantined.num_rows
            q_table = self._format_quarantine_table(quarantined)
            q_props = CommitProperties(
                custom_metadata={"_aegis_batch_id": batch_id, **dict(metadata)}
            )
            if self._quarantine_table is not None:
                write_deltalake(
                    self._quarantine_uri,
                    q_table,
                    mode="append",
                    storage_options=self._storage_options,
                    commit_properties=q_props,
                )
            else:
                write_deltalake(
                    self._quarantine_uri,
                    q_table,
                    mode="error",
                    storage_options=self._storage_options,
                    commit_properties=q_props,
                )
            self._quarantine_table = DeltaTable(
                self._quarantine_uri, storage_options=self._storage_options
            )

        if released_row_ids and self._quarantine_table is not None:
            n_released = self._mark_quarantine_released(released_row_ids, batch_id)

        # Phase 2: Admitted writes to protected table
        admitted_meta = {"_aegis_batch_id": batch_id, **dict(metadata)}
        commit_props = CommitProperties(custom_metadata=admitted_meta)

        if self._table is None:
            # Table does not exist yet. Initialize it at version 0.
            self._ensure_tables_initialized()
            # Now advance to version 1 with the batch or empty batch
            if admitted is not None and admitted.num_rows > 0:
                n_admitted = admitted.num_rows
                admitted_tbl = pa.Table.from_batches([admitted])
            else:
                schema = self.describe_schema()
                admitted_tbl = pa.Table.from_batches([], schema=schema)
            write_deltalake(
                self._table_uri,
                admitted_tbl,
                mode="append",
                storage_options=self._storage_options,
                commit_properties=commit_props,
            )
        else:
            if admitted is not None and admitted.num_rows > 0:
                n_admitted = admitted.num_rows
                admitted_tbl = pa.Table.from_batches([admitted])
            else:
                schema = self.describe_schema()
                admitted_tbl = pa.Table.from_batches([], schema=schema)
            write_deltalake(
                self._table_uri,
                admitted_tbl,
                mode="append",
                storage_options=self._storage_options,
                commit_properties=commit_props,
            )

        self._committed_batch_ids.add(batch_id)
        self._refresh_tables()
        new_wm = self.current_watermark()

        return CommitResult(
            new_watermark=new_wm,
            admitted_rows=n_admitted,
            quarantined_rows=n_quarantined,
            released_rows=n_released,
            already_committed=False,
        )

    def _format_quarantine_table(self, batch: pa.RecordBatch) -> pa.Table:
        if self._quarantine_mode == "AUGMENTED":
            return pa.Table.from_batches([batch])

        # JSON_BLOB mode: pack protected table columns into payload_json string column
        protected_cols = [c for c in batch.schema.names if c not in AUDIT_COLUMNS]
        audit_cols = [c for c in batch.schema.names if c in AUDIT_COLUMNS]

        rows_json: list[str] = []
        for i in range(batch.num_rows):
            row_dict = {col: batch[col][i].as_py() for col in protected_cols}
            rows_json.append(json.dumps(row_dict))

        fields = [pa.field("payload_json", pa.string(), False)]
        cols: list[pa.Array] = [pa.array(rows_json, type=pa.string())]

        for ac in audit_cols:
            fields.append(batch.schema.field(ac))
            cols.append(batch[ac])

        return pa.Table.from_arrays(cols, schema=pa.schema(fields))

    def _mark_quarantine_released(self, released_row_ids: Sequence[str], batch_id: str) -> int:
        if self._quarantine_table is None:
            return 0
        q_tbl = self._quarantine_table.to_pyarrow_table()
        if q_tbl.num_rows == 0 or "_aegis_row_id" not in q_tbl.column_names:
            return 0

        target_ids = set(released_row_ids)
        row_ids = q_tbl["_aegis_row_id"].to_pylist()
        states = q_tbl["_aegis_state"].to_pylist()
        now_dt = datetime.now(timezone.utc)

        new_states: list[str] = []
        new_rel_batches: list[Optional[str]] = []
        new_rel_ats: list[Optional[datetime]] = []
        released_count = 0

        existing_rel_batches = (
            q_tbl["_aegis_release_batch_id"].to_pylist()
            if "_aegis_release_batch_id" in q_tbl.column_names
            else [None] * q_tbl.num_rows
        )
        existing_rel_ats = (
            q_tbl["_aegis_released_at"].to_pylist()
            if "_aegis_released_at" in q_tbl.column_names
            else [None] * q_tbl.num_rows
        )

        has_vault = "_aegis_raw_vault" in q_tbl.column_names
        existing_vaults = q_tbl["_aegis_raw_vault"].to_pylist() if has_vault else []
        new_vaults: list[Optional[str]] = []

        for i, rid in enumerate(row_ids):
            if rid in target_ids and states[i] != "RELEASED":
                new_states.append("RELEASED")
                new_rel_batches.append(batch_id)
                new_rel_ats.append(now_dt)
                if has_vault:
                    new_vaults.append(None)  # Cryptographically shred vault on release
                released_count += 1
            else:
                new_states.append(states[i])
                new_rel_batches.append(existing_rel_batches[i])
                new_rel_ats.append(existing_rel_ats[i])
                if has_vault:
                    new_vaults.append(existing_vaults[i])

        updated_tbl = q_tbl
        updated_tbl = updated_tbl.set_column(
            updated_tbl.schema.get_field_index("_aegis_state"),
            "_aegis_state",
            pa.array(new_states, type=pa.string()),
        )
        if has_vault:
            updated_tbl = updated_tbl.set_column(
                updated_tbl.schema.get_field_index("_aegis_raw_vault"),
                "_aegis_raw_vault",
                pa.array(new_vaults, type=pa.string()),
            )
        if "_aegis_release_batch_id" in updated_tbl.column_names:
            updated_tbl = updated_tbl.set_column(
                updated_tbl.schema.get_field_index("_aegis_release_batch_id"),
                "_aegis_release_batch_id",
                pa.array(new_rel_batches, type=pa.string()),
            )
        else:
            updated_tbl = updated_tbl.append_column(
                "_aegis_release_batch_id", pa.array(new_rel_batches, type=pa.string())
            )

        ts_type = pa.timestamp("us", tz="UTC")
        if "_aegis_released_at" in updated_tbl.column_names:
            updated_tbl = updated_tbl.set_column(
                updated_tbl.schema.get_field_index("_aegis_released_at"),
                "_aegis_released_at",
                pa.array(new_rel_ats, type=ts_type),
            )
        else:
            updated_tbl = updated_tbl.append_column(
                "_aegis_released_at", pa.array(new_rel_ats, type=ts_type)
            )

        write_deltalake(
            self._quarantine_uri,
            updated_tbl,
            mode="overwrite",
            storage_options=self._storage_options,
            commit_properties=CommitProperties(
                custom_metadata={"_aegis_batch_id": batch_id, "action": "release"}
            ),
        )
        self._quarantine_table = DeltaTable(
            self._quarantine_uri, storage_options=self._storage_options
        )
        return released_count

    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
        self._refresh_tables()
        if self._quarantine_table is None:
            # Table does not exist
            return pa.Table.from_batches([], schema=pa.schema([]))

        tbl = self._quarantine_table.to_pyarrow_table()
        if tbl.num_rows == 0:
            return tbl

        mask = [True] * tbl.num_rows

        if flt.policy_hash is not None and "_aegis_policy_hash" in tbl.column_names:
            vals = tbl["_aegis_policy_hash"].to_pylist()
            mask = [m and (v == flt.policy_hash) for m, v in zip(mask, vals)]

        if flt.state is not None and "_aegis_state" in tbl.column_names:
            vals = tbl["_aegis_state"].to_pylist()
            mask = [m and (v == flt.state) for m, v in zip(mask, vals)]

        if flt.reason is not None and "_aegis_reason" in tbl.column_names:
            vals = tbl["_aegis_reason"].to_pylist()
            mask = [m and (v == flt.reason) for m, v in zip(mask, vals)]

        if flt.class_ids is not None and "_aegis_class_id" in tbl.column_names:
            cids = set(flt.class_ids)
            vals = tbl["_aegis_class_id"].to_pylist()
            mask = [m and (v in cids) for m, v in zip(mask, vals)]

        indices = [i for i, m in enumerate(mask) if m]
        if flt.limit is not None and flt.limit > 0:
            indices = indices[: flt.limit]

        if not indices:
            return pa.Table.from_batches([], schema=tbl.schema)

        return tbl.take(pa.array(indices, type=pa.int64()))

    def stream_changes(self, since: str, columns: Sequence[str]) -> Iterator[ChangeSet]:
        self._refresh_tables()
        if self._table is None:
            return

        since_v = int(since)
        curr_v = self._table.version()

        for v in range(since_v + 1, curr_v + 1):
            dt_curr = DeltaTable(self._table_uri, version=v, storage_options=self._storage_options)
            dt_prev = (
                DeltaTable(self._table_uri, version=v - 1, storage_options=self._storage_options)
                if v > 0
                else None
            )

            # Check if commit has Aegis metadata
            foreign = True
            try:
                for entry in dt_curr.history():
                    if entry.get("version") == v:
                        if "_aegis_batch_id" in entry:
                            foreign = False
                        break
            except Exception:
                pass

            curr_files = set(dt_curr.file_uris())
            prev_files = set(dt_prev.file_uris()) if dt_prev is not None else set()

            added_files = curr_files - prev_files
            removed_files = prev_files - curr_files

            # Read QI columns of added files
            inserted_tbl: Optional[pa.Table] = None
            if added_files:
                tbls = []
                for f in added_files:
                    try:
                        table_schema = pa.schema(dt_curr.schema())
                        read_cols = [c for c in columns if c in table_schema.names]
                        tbls.append(pq.read_table(f, columns=read_cols if read_cols else None))
                    except Exception as ex:
                        logger.warning("Failed to read added parquet file %s: %s", f, ex)
                if tbls:
                    inserted_tbl = pa.concat_tables(tbls)

            deleted_tbl: Optional[pa.Table] = None
            if removed_files:
                tbls = []
                for f in removed_files:
                    try:
                        table_schema = pa.schema(dt_curr.schema())
                        read_cols = [c for c in columns if c in table_schema.names]
                        tbls.append(pq.read_table(f, columns=read_cols if read_cols else None))
                    except Exception as ex:
                        logger.warning("Failed to read removed parquet file %s: %s", f, ex)
                if tbls:
                    deleted_tbl = pa.concat_tables(tbls)

            inserted_batch = (
                inserted_tbl.to_batches()[0]
                if (inserted_tbl and inserted_tbl.num_rows > 0)
                else None
            )
            deleted_batch = (
                deleted_tbl.to_batches()[0] if (deleted_tbl and deleted_tbl.num_rows > 0) else None
            )

            yield ChangeSet(
                watermark=str(v),
                inserted=inserted_batch,
                deleted=deleted_batch,
                foreign=foreign,
            )

    def stage1_bounds(self, columns: Sequence[str]) -> Stage1Bounds:
        self._refresh_tables()
        wm = self.current_watermark()
        if self._table is None:
            empty_fields = [
                pa.field("unit_id", pa.string(), False),
                pa.field("row_count", pa.int64(), False),
            ]
            for col in columns:
                empty_fields.append(pa.field(f"{col}__min", pa.null()))
                empty_fields.append(pa.field(f"{col}__max", pa.null()))
            return Stage1Bounds(
                watermark=wm,
                table=pa.Table.from_batches([], schema=pa.schema(empty_fields)),
                coverage_ok=True,
            )

        raw_actions = self._table.get_add_actions(flatten=True)
        actions = pa.table(raw_actions)

        if actions.num_rows == 0:
            empty_fields = [
                pa.field("unit_id", pa.string(), False),
                pa.field("row_count", pa.int64(), False),
            ]
            for col in columns:
                empty_fields.append(pa.field(f"{col}__min", pa.null()))
                empty_fields.append(pa.field(f"{col}__max", pa.null()))
            return Stage1Bounds(
                watermark=wm,
                table=pa.Table.from_batches([], schema=pa.schema(empty_fields)),
                coverage_ok=True,
            )

        fields: list[pa.Field] = [
            pa.field("unit_id", pa.string(), False),
            pa.field("row_count", pa.int64(), False),
        ]
        cols: list[pa.Array] = [
            actions["path"],
            actions["num_records"],
        ]

        coverage_ok = True
        for col in columns:
            min_col_name = f"min.{col}"
            max_col_name = f"max.{col}"
            out_min_name = f"{col}__min"
            out_max_name = f"{col}__max"

            if min_col_name in actions.column_names and max_col_name in actions.column_names:
                min_arr = actions[min_col_name]
                max_arr = actions[max_col_name]
                fields.append(pa.field(out_min_name, min_arr.type))
                fields.append(pa.field(out_max_name, max_arr.type))
                cols.append(min_arr)
                cols.append(max_arr)
            else:
                coverage_ok = False
                fields.append(pa.field(out_min_name, pa.null()))
                fields.append(pa.field(out_max_name, pa.null()))
                null_arr = pa.nulls(actions.num_rows)
                cols.append(null_arr)
                cols.append(null_arr)

        bounds_tbl = pa.Table.from_arrays(cols, schema=pa.schema(fields))
        return Stage1Bounds(
            watermark=wm,
            table=bounds_tbl,
            coverage_ok=coverage_ok,
        )

    def delete(self, rows: pa.Table, batch_id: str) -> CommitResult:
        self._refresh_tables()
        if self._table is None or rows.num_rows == 0:
            return CommitResult(
                new_watermark=self.current_watermark(),
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=0,
                already_committed=False,
            )

        # Construct SQL predicate
        predicates = []
        for i in range(rows.num_rows):
            row_conds = []
            for col in rows.column_names:
                val = rows[col][i].as_py()
                if val is None:
                    row_conds.append(f"{col} IS NULL")
                elif isinstance(val, (int, float)):
                    row_conds.append(f"{col} = {val}")
                else:
                    safe_val = str(val).replace("'", "''")
                    row_conds.append(f"{col} = '{safe_val}'")
            predicates.append(f"({' AND '.join(row_conds)})")

        predicate = " OR ".join(predicates)
        commit_props = CommitProperties(
            custom_metadata={"_aegis_batch_id": batch_id, "action": "delete"}
        )
        self._table.delete(predicate, commit_properties=commit_props)
        self._refresh_tables()

        return CommitResult(
            new_watermark=self.current_watermark(),
            admitted_rows=0,
            quarantined_rows=0,
            released_rows=0,
            already_committed=False,
        )

    def check_enforcement(self) -> EnforcementReport:
        p = Path(self._table_uri)
        writable = os.access(p if p.exists() else p.parent, os.W_OK)
        return EnforcementReport(
            scope="delta_table",
            foreign_writers_detected=False,
            details={"writable": writable, "uri": self._table_uri},
        )

    def delete_quarantined(self, row_ids: Sequence[str], batch_id: str = "erasure") -> int:
        self._refresh_tables()
        if self._quarantine_table is None or not row_ids:
            return 0
        q_tbl = self._quarantine_table.to_pyarrow_table()
        if q_tbl.num_rows == 0 or "_aegis_row_id" not in q_tbl.column_names:
            return 0
        target_set = {str(r) for r in row_ids}
        rids = q_tbl["_aegis_row_id"].to_pylist()
        keep_indices = [i for i, r in enumerate(rids) if str(r) not in target_set]
        removed = q_tbl.num_rows - len(keep_indices)
        if removed > 0:
            updated_tbl = (
                q_tbl.take(pa.array(keep_indices, type=pa.int64()))
                if keep_indices
                else pa.Table.from_batches([], schema=q_tbl.schema)
            )
            write_deltalake(
                self._quarantine_uri,
                updated_tbl,
                mode="overwrite",
                storage_options=self._storage_options,
                commit_properties=CommitProperties(
                    custom_metadata={"_aegis_batch_id": batch_id, "action": "erase"}
                ),
            )
            self._quarantine_table = DeltaTable(
                self._quarantine_uri, storage_options=self._storage_options
            )
        return int(removed)

    def active_policy_metadata(self) -> tuple[Optional[str], int]:
        self._refresh_tables()
        return self._active_policy_hash, self._active_policy_epoch

    def set_active_policy_metadata(self, policy_hash: str, epoch: int) -> None:
        self._active_policy_hash = policy_hash
        self._active_policy_epoch = int(epoch)
        if self._table is not None:
            empty_tbl = pa.Table.from_batches([], schema=self.describe_schema())
            write_deltalake(
                self._table_uri,
                empty_tbl,
                mode="append",
                storage_options=self._storage_options,
                commit_properties=CommitProperties(
                    custom_metadata={
                        "_aegis_batch_id": f"__policy_epoch_{epoch}_{policy_hash[:12]}",
                        "policy_hash": policy_hash,
                        "policy_epoch": str(int(epoch)),
                    }
                ),
            )
            self._refresh_tables()

    def replace_protected_table(
        self,
        new_table: pa.Table,
        policy_hash: str,
        epoch: int,
        batch_id: str,
    ) -> str:
        tbl_to_write = new_table
        if "_aegis_policy_epoch" not in tbl_to_write.column_names:
            ep_arr = pa.array([int(epoch)] * tbl_to_write.num_rows, type=pa.int64())
            tbl_to_write = tbl_to_write.append_column(
                pa.field("_aegis_policy_epoch", pa.int64(), nullable=True), ep_arr
            )
        write_deltalake(
            self._table_uri,
            tbl_to_write,
            mode="overwrite",
            schema_mode="overwrite",
            storage_options=self._storage_options,
            commit_properties=CommitProperties(
                custom_metadata={
                    "_aegis_batch_id": batch_id,
                    "policy_hash": policy_hash,
                    "policy_epoch": str(int(epoch)),
                    "migration": "true",
                }
            ),
        )
        self._active_policy_hash = policy_hash
        self._active_policy_epoch = int(epoch)
        self._schema = tbl_to_write.schema
        self._refresh_tables()
        return self.current_watermark()

    def update_quarantine_rows(
        self,
        updated_batch: pa.RecordBatch,
        new_policy_hash: str,
        batch_id: str,
    ) -> int:
        if updated_batch.num_rows == 0:
            return 0
        self._refresh_tables()
        if self._quarantine_table is None:
            return 0
        q_tbl = self._quarantine_table.to_pyarrow_table()
        if q_tbl.num_rows == 0 or "_aegis_row_id" not in q_tbl.column_names:
            return 0
        target_ids = {str(r) for r in updated_batch["_aegis_row_id"].to_pylist()}
        keep_mask = pa.array([str(r) not in target_ids for r in q_tbl["_aegis_row_id"].to_pylist()])
        kept_tbl = q_tbl.filter(keep_mask)
        upd_tbl = self._format_quarantine_table(updated_batch)
        if kept_tbl.num_rows > 0:
            merged_tbl = pa.concat_tables([kept_tbl, upd_tbl], promote_options="default")
        else:
            merged_tbl = upd_tbl
        write_deltalake(
            self._quarantine_uri,
            merged_tbl,
            mode="overwrite",
            schema_mode="overwrite",
            storage_options=self._storage_options,
            commit_properties=CommitProperties(
                custom_metadata={
                    "_aegis_batch_id": batch_id,
                    "policy_hash": new_policy_hash,
                    "action": "update_quarantine",
                }
            ),
        )
        self._quarantine_table = DeltaTable(
            self._quarantine_uri, storage_options=self._storage_options
        )
        return int(updated_batch.num_rows)

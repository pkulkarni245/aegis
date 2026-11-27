"""DuckDB storage adapter per LLR-DDB-001..009 and AEG-ADP-011."""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Iterator, Mapping, Optional, Sequence

import duckdb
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
from aegis.exceptions import CommitConflictError, StalePolicyEpochError

_MIN_MAX_REGEX = re.compile(r"\[Min:\s*(.*?),\s*Max:\s*(.*?)(\]|,)")


class DuckDBAdapter(StorageAdapter):
    """StorageAdapter implementation using DuckDB for local analytics and streaming gates."""

    def __init__(
        self,
        database: str = ":memory:",
        table: str = "patients",
        *,
        schema: str = "main",
        quarantine_schema: str = "aegis_quarantine",
        meta_schema: str = "aegis_meta",
        quarantine_mode: str = "AUGMENTED",
        checkpoint_every_commits: int = 0,
        cluster_writes: bool = False,
        initial_schema: Optional[pa.Schema] = None,
        engine: Optional[Any] = None,
    ) -> None:
        self.database = database
        self.table = table
        self.schema = schema
        self.quarantine_schema = quarantine_schema
        self.meta_schema = meta_schema
        self.quarantine_mode = quarantine_mode.upper()
        self.checkpoint_every_commits = checkpoint_every_commits
        self.cluster_writes = cluster_writes
        self.initial_schema = initial_schema
        self.engine = engine

        self._con: Optional[duckdb.DuckDBPyConnection] = None
        self._lock = threading.RLock()
        self._is_connected = False
        self._commit_counter = 0

    def connect(self) -> None:
        """Establish connection to DuckDB."""
        if self._is_connected and self._con is not None:
            return
        self._con = duckdb.connect(self.database)
        self._is_connected = True

    def close(self) -> None:
        """Close connection to DuckDB."""
        if self._con is not None:
            try:
                self._con.close()
            except Exception:
                pass
            self._con = None
        self._is_connected = False

    def _get_con(self) -> duckdb.DuckDBPyConnection:
        if not self._is_connected or self._con is None:
            self.connect()
        assert self._con is not None
        return self._con

    def _table_exists(
        self, con: duckdb.DuckDBPyConnection, schema_name: str, table_name: str
    ) -> bool:
        with self._lock:
            cur = con.cursor()
            row = cur.execute(
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_schema = ? AND table_name = ?",
                [schema_name, table_name],
            ).fetchone()
            return bool(row and row[0] > 0)

    def prepare(self) -> None:
        """Initialize metadata tables, quarantine table, and columns (LLR-DDB-002)."""
        con = self._get_con()

        # 1. Create schemas
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {self.schema}")
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {self.meta_schema}")
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {self.quarantine_schema}")

        # 2. Create meta.versions
        con.execute(
            f"CREATE TABLE IF NOT EXISTS {self.meta_schema}.versions ("
            f"table_name VARCHAR PRIMARY KEY, version BIGINT NOT NULL, "
            f"policy_hash VARCHAR, policy_epoch BIGINT DEFAULT 1)"
        )
        con.execute(
            f"ALTER TABLE {self.meta_schema}.versions ADD COLUMN IF NOT EXISTS policy_hash VARCHAR"
        )
        con.execute(
            f"ALTER TABLE {self.meta_schema}.versions "
            f"ADD COLUMN IF NOT EXISTS policy_epoch BIGINT DEFAULT 1"
        )

        # 3. Create meta.batches
        con.execute(
            f"CREATE TABLE IF NOT EXISTS {self.meta_schema}.batches ("
            f"table_name VARCHAR, batch_id VARCHAR, version BIGINT, "
            f"admitted BIGINT, quarantined BIGINT, released BIGINT, "
            f"committed_at TIMESTAMP, metadata_json VARCHAR, "
            f"PRIMARY KEY (table_name, batch_id))"
        )

        # 4. Create protected table if initial_schema provided and table does not exist
        tbl_exists = self._table_exists(con, self.schema, self.table)

        if not tbl_exists and self.initial_schema is not None:
            empty_tbl = pa.Table.from_batches([], schema=self.initial_schema)
            con.register("_aegis_init_view", empty_tbl)
            con.execute(
                f"CREATE TABLE {self.schema}.{self.table} AS SELECT * FROM _aegis_init_view"
            )
            con.unregister("_aegis_init_view")
            tbl_exists = True

        if tbl_exists:
            # Add _aegis_batch_id and _aegis_policy_epoch if absent
            con.execute(
                f"ALTER TABLE {self.schema}.{self.table} "
                f"ADD COLUMN IF NOT EXISTS _aegis_batch_id VARCHAR"
            )
            con.execute(
                f"ALTER TABLE {self.schema}.{self.table} "
                f"ADD COLUMN IF NOT EXISTS _aegis_policy_epoch BIGINT DEFAULT 1"
            )

        # 5. Create quarantine table
        q_table_name = f"{self.table}_quarantine"
        q_exists = self._table_exists(con, self.quarantine_schema, q_table_name)

        if not q_exists:
            self._create_quarantine_table(con, q_table_name)
        else:
            con.execute(
                f"ALTER TABLE {self.quarantine_schema}.{q_table_name} "
                f"ADD COLUMN IF NOT EXISTS _aegis_raw_vault VARCHAR"
            )

        # 6. Initialize version row
        ver_row = con.execute(
            f"SELECT count(*) FROM {self.meta_schema}.versions WHERE table_name = ?",
            [self.table],
        ).fetchone()
        ver_exists = bool(ver_row and ver_row[0] > 0)
        if not ver_exists:
            con.execute(
                f"INSERT INTO {self.meta_schema}.versions "
                f"(table_name, version, policy_hash, policy_epoch) "
                f"VALUES (?, 0, NULL, 1)",
                [self.table],
            )

    def _create_quarantine_table(self, con: duckdb.DuckDBPyConnection, q_table_name: str) -> None:
        audit_fields = [
            pa.field("_aegis_row_id", pa.string(), False),
            pa.field("_aegis_batch_id", pa.string(), False),
            pa.field("_aegis_policy_hash", pa.string(), False),
            pa.field("_aegis_reason", pa.string(), False),
            pa.field("_aegis_quarantined_at", pa.timestamp("us", tz="UTC"), False),
            pa.field("_aegis_class_id", pa.string(), False),
            pa.field("_aegis_state", pa.string(), False),
            pa.field("_aegis_released_at", pa.timestamp("us", tz="UTC"), True),
            pa.field("_aegis_release_batch_id", pa.string(), True),
            pa.field("_aegis_raw_vault", pa.string(), True),
        ]

        if self.quarantine_mode == "JSON_BLOB":
            fields = list(audit_fields)
            fields.append(pa.field("payload_json", pa.string(), False))
        else:
            prot_schema = self.describe_schema()
            non_audit = [f for f in prot_schema if f.name not in AUDIT_COLUMNS]
            fields = non_audit + audit_fields

        empty_q = pa.Table.from_batches([], schema=pa.schema(fields))
        con.register("_aegis_empty_q", empty_q)
        con.execute(
            f"CREATE TABLE {self.quarantine_schema}.{q_table_name} AS SELECT * FROM _aegis_empty_q"
        )
        con.unregister("_aegis_empty_q")

    def capabilities(self) -> Capabilities:
        return Capabilities(
            atomic_multi_table=True,
            change_feed=True,
            stage1_bounds=True,
            deletes=True,
            permission_check=True,
            row_counts=True,
            batch_id_column=True,
        )

    def describe_schema(self) -> pa.Schema:
        con = self._get_con()
        tbl_exists = self._table_exists(con, self.schema, self.table)
        if not tbl_exists:
            return self.initial_schema if self.initial_schema is not None else pa.schema([])

        reader = con.execute(f"SELECT * FROM {self.schema}.{self.table} LIMIT 0").arrow()
        tbl = reader.read_all()
        return tbl.schema

    def sample(self, rows: int, seed: int) -> pa.Table:
        con = self._get_con()
        count_res = con.execute(f"SELECT count(*) FROM {self.schema}.{self.table}").fetchone()
        count = count_res[0] if count_res else 0
        if count == 0:
            empty_schema = self.describe_schema()
            return pa.Table.from_batches([], schema=empty_schema)
        if count <= rows:
            return con.execute(f"SELECT * FROM {self.schema}.{self.table}").arrow().read_all()

        query = f"SELECT * FROM {self.schema}.{self.table} USING SAMPLE {rows} (reservoir, {seed})"
        return con.execute(query).arrow().read_all()

    def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]:
        con = self._get_con()
        cur = con.cursor()
        cur.execute("BEGIN TRANSACTION")
        wm = str(self.current_watermark())

        empty_schema = self.describe_schema()
        sub_cols = (
            [c for c in columns if c in empty_schema.names] if columns else list(empty_schema.names)
        )
        tbl_exists = self._table_exists(cur, self.schema, self.table)

        if not tbl_exists:
            cur.execute("COMMIT")
            sub_schema = pa.schema([empty_schema.field(c) for c in sub_cols])
            reader = pa.RecordBatchReader.from_batches(sub_schema, [])
            return wm, reader

        col_str = ", ".join(f'"{c}"' for c in sub_cols) if sub_cols else "*"
        query = f"SELECT {col_str} FROM {self.schema}.{self.table}"
        inner_reader = cur.execute(query).arrow(65536)
        schema = inner_reader.schema

        def _batch_gen() -> Iterator[pa.RecordBatch]:
            try:
                for batch in inner_reader:
                    yield batch
            finally:
                try:
                    cur.execute("COMMIT")
                except Exception:
                    pass

        reader = pa.RecordBatchReader.from_batches(schema, _batch_gen())
        return wm, reader

    def current_watermark(self) -> str:
        con = self._get_con()
        try:
            res = con.execute(
                f"SELECT version FROM {self.meta_schema}.versions WHERE table_name = ?",
                [self.table],
            ).fetchone()
            if res:
                return str(res[0])
        except Exception:
            pass
        return "0"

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

    def _apply_release_marking(
        self,
        con: duckdb.DuckDBPyConnection,
        q_table: str,
        released_row_ids: Sequence[str],
        batch_id: str,
    ) -> int:
        if not released_row_ids:
            return 0
        now_dt = datetime.now(timezone.utc)
        placeholders = ", ".join(["?"] * len(released_row_ids))
        has_vault_row = con.execute(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_schema = ? AND table_name = ? AND column_name = '_aegis_raw_vault'",
            [self.quarantine_schema, q_table],
        ).fetchone()
        vault_sql = ", _aegis_raw_vault = NULL" if (has_vault_row and has_vault_row[0] > 0) else ""
        res = con.execute(
            f"UPDATE {self.quarantine_schema}.{q_table} "
            f"SET _aegis_state = 'RELEASED', _aegis_released_at = ?, "
            f"_aegis_release_batch_id = ?{vault_sql} "
            f"WHERE _aegis_row_id IN ({placeholders}) AND _aegis_state != 'RELEASED'",
            [now_dt, batch_id, *released_row_ids],
        )
        fetched = res.fetchall() if res else []
        return int(fetched[0][0]) if fetched else len(released_row_ids)

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        con = self._get_con()
        q_table = f"{self.table}_quarantine"

        # 1. Check idempotency in batches table
        existing = con.execute(
            f"SELECT version, admitted, quarantined, released FROM {self.meta_schema}.batches "
            f"WHERE table_name = ? AND batch_id = ?",
            [self.table, batch_id],
        ).fetchone()

        if existing is not None:
            stored_wm = str(existing[0])
            rel_cnt = 0
            if released_row_ids:
                rel_cnt = self._apply_release_marking(con, q_table, released_row_ids, batch_id)
            return CommitResult(
                new_watermark=stored_wm,
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=rel_cnt,
                already_committed=True,
            )

        # 2. Check watermark conflict and active policy CAS
        cur_wm = self.current_watermark()
        if expected_watermark != cur_wm:
            raise CommitConflictError(
                f"Watermark mismatch on {self.table}: "
                f"expected '{expected_watermark}', current '{cur_wm}'"
            )
        active_hash, active_epoch = self.active_policy_metadata()
        req_hash = metadata.get("policy_hash")
        if active_hash is not None and req_hash is not None and req_hash != active_hash:
            raise StalePolicyEpochError(
                f"Policy hash mismatch on {self.table}: "
                f"replica '{req_hash}' != active '{active_hash}'"
            )

        admitted_rows = admitted.num_rows if admitted is not None else 0
        quarantined_rows = quarantined.num_rows if quarantined is not None else 0

        # 3. Transactional atomic commit (LLR-DDB-003)
        con.execute("BEGIN TRANSACTION")
        try:
            # Insert admitted rows
            if admitted is not None and admitted.num_rows > 0:
                adm_batch = admitted
                if self.cluster_writes and self.engine is not None:
                    try:
                        indices = self.engine.morton_sort_indices(adm_batch)
                        adm_batch = adm_batch.take(indices)
                    except Exception:
                        pass

                if "_aegis_batch_id" not in adm_batch.schema.names:
                    bid_arr = pa.array([batch_id] * adm_batch.num_rows, type=pa.string())
                    adm_batch = adm_batch.append_column(
                        pa.field("_aegis_batch_id", pa.string(), nullable=False), bid_arr
                    )
                if "_aegis_policy_epoch" not in adm_batch.schema.names:
                    has_ep_col = con.execute(
                        "SELECT count(*) FROM information_schema.columns "
                        "WHERE table_schema = ? AND table_name = ? "
                        "AND column_name = '_aegis_policy_epoch'",
                        [self.schema, self.table],
                    ).fetchone()
                    if has_ep_col and has_ep_col[0] > 0:
                        ep_arr = pa.array([active_epoch] * adm_batch.num_rows, type=pa.int64())
                        adm_batch = adm_batch.append_column(
                            pa.field("_aegis_policy_epoch", pa.int64(), nullable=True), ep_arr
                        )

                con.register("_aegis_adm_view", adm_batch)
                con.execute(
                    f"INSERT INTO {self.schema}.{self.table} BY NAME SELECT * FROM _aegis_adm_view"
                )
                con.unregister("_aegis_adm_view")

            # Insert quarantined rows
            if quarantined is not None and quarantined.num_rows > 0:
                con.register("_aegis_q_view", quarantined)
                if self.quarantine_mode == "JSON_BLOB":
                    non_audit_cols = [c for c in quarantined.schema.names if c not in AUDIT_COLUMNS]
                    audit_cols_present = [c for c in AUDIT_COLUMNS if c in quarantined.schema.names]
                    audit_cols_sql = ", ".join(audit_cols_present) if audit_cols_present else ""
                    if non_audit_cols:
                        pack_args = ", ".join(f'"{c}" := "{c}"' for c in non_audit_cols)
                        json_expr = f"to_json(struct_pack({pack_args})) AS payload_json"
                    else:
                        json_expr = "to_json('{}') AS payload_json"
                    select_cols = f"{audit_cols_sql}, {json_expr}" if audit_cols_sql else json_expr
                    con.execute(
                        f"INSERT INTO {self.quarantine_schema}.{q_table} BY NAME "
                        f"SELECT {select_cols} FROM _aegis_q_view"
                    )
                else:
                    con.execute(
                        f"INSERT INTO {self.quarantine_schema}.{q_table} BY NAME "
                        f"SELECT * FROM _aegis_q_view"
                    )
                con.unregister("_aegis_q_view")

            # Release marking
            released_rows = 0
            if released_row_ids:
                released_rows = self._apply_release_marking(
                    con, q_table, released_row_ids, batch_id
                )

            # Advance watermark
            new_version = int(cur_wm) + 1
            con.execute(
                f"UPDATE {self.meta_schema}.versions SET version = ? WHERE table_name = ?",
                [new_version, self.table],
            )

            # Insert batches record
            meta_json = json.dumps(dict(metadata))
            con.execute(
                f"INSERT INTO {self.meta_schema}.batches VALUES "
                f"(?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?)",
                [
                    self.table,
                    batch_id,
                    new_version,
                    admitted_rows,
                    quarantined_rows,
                    released_rows,
                    meta_json,
                ],
            )

            con.execute("COMMIT")
        except Exception as e:
            con.execute("ROLLBACK")
            raise e

        # Periodic checkpoint if configured
        self._commit_counter += 1
        if (
            self.checkpoint_every_commits > 0
            and self._commit_counter % self.checkpoint_every_commits == 0
        ):
            try:
                con.execute("CHECKPOINT")
            except Exception:
                pass

        return CommitResult(
            new_watermark=str(new_version),
            admitted_rows=admitted_rows,
            quarantined_rows=quarantined_rows,
            released_rows=released_rows,
            already_committed=False,
        )

    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
        with self._lock:
            con = self._get_con()
            q_table = f"{self.table}_quarantine"

            q_exists = self._table_exists(con, self.quarantine_schema, q_table)
            if not q_exists:
                empty_schema = self.describe_schema()
                return pa.Table.from_batches([], schema=empty_schema)

            clauses: list[str] = []
            params: list[Any] = []

            if flt.policy_hash is not None:
                clauses.append("_aegis_policy_hash = ?")
                params.append(flt.policy_hash)

            if flt.state is not None:
                clauses.append("_aegis_state = ?")
                params.append(flt.state)

            if flt.reason is not None:
                clauses.append("_aegis_reason = ?")
                params.append(flt.reason)

            if flt.class_ids is not None and len(flt.class_ids) > 0:
                placeholders = ", ".join(["?"] * len(flt.class_ids))
                clauses.append(f"_aegis_class_id IN ({placeholders})")
                params.extend(flt.class_ids)

            where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            limit_sql = f" LIMIT {flt.limit}" if flt.limit is not None else ""
            query = f"SELECT * FROM {self.quarantine_schema}.{q_table}{where_sql}{limit_sql}"

            cur = con.cursor()
            reader = cur.execute(query, params).arrow()
            return reader.read_all()

    def stream_changes(self, since: str, columns: Sequence[str]) -> Iterator[ChangeSet]:
        with self._lock:
            con = self._get_con()
            since_ver = int(since) if since.isdigit() else -1
            cur = con.cursor()
            rows = cur.execute(
                f"SELECT version, batch_id FROM {self.meta_schema}.batches "
                f"WHERE table_name = ? AND version > ? ORDER BY version",
                [self.table, since_ver],
            ).fetchall()

            results: list[ChangeSet] = []
            for ver, batch_id in rows:
                col_str = ", ".join(columns) if columns else "*"
                query = (
                    f"SELECT {col_str} FROM {self.schema}.{self.table} WHERE _aegis_batch_id = ?"
                )
                reader = cur.execute(query, [batch_id]).arrow()
                tbl = reader.read_all().combine_chunks()
                batches = tbl.to_batches()
                ins_batch = batches[0] if batches else None
                results.append(
                    ChangeSet(
                        watermark=str(ver),
                        inserted=ins_batch,
                        deleted=None,
                        foreign=False,
                    )
                )
        yield from results

    def stage1_bounds(self, columns: Sequence[str]) -> Stage1Bounds:
        con = self._get_con()
        wm = str(self.current_watermark())

        tbl_exists = self._table_exists(con, self.schema, self.table)
        if not tbl_exists:
            empty_tbl = pa.Table.from_batches([], schema=pa.schema([("unit_id", pa.string())]))
            return Stage1Bounds(watermark=wm, table=empty_tbl, coverage_ok=False)

        cnt_res = con.execute(f"SELECT count(*) FROM {self.schema}.{self.table}").fetchone()
        count = int(cnt_res[0]) if cnt_res is not None else 0

        storage_tbl = (
            con.execute(
                f"SELECT row_group_id, column_name, segment_type, count, stats "
                f"FROM pragma_storage_info('{self.table}') WHERE segment_type != 'VALIDITY'"
            )
            .arrow()
            .read_all()
        )

        table_schema = self.describe_schema()
        row_groups: dict[int, dict[str, Any]] = {}
        first_col: Optional[str] = None

        for r in storage_tbl.to_pylist():
            rg_id = r["row_group_id"]
            col = r["column_name"]
            if first_col is None:
                first_col = col

            if rg_id not in row_groups:
                row_groups[rg_id] = {"count": 0, "bounds": {}}

            if col == first_col:
                row_groups[rg_id]["count"] += r["count"]

            stats_str = str(r.get("stats") or "")
            m = _MIN_MAX_REGEX.search(stats_str)
            if m:
                mn_raw = m.group(1).strip()
                mx_raw = m.group(2).strip()

                col_field = table_schema.field(col) if col in table_schema.names else None
                dtype = col_field.type if col_field is not None else pa.float64()

                try:
                    if pa.types.is_integer(dtype) or pa.types.is_date(dtype):
                        v_min: Any = int(mn_raw)
                        v_max: Any = int(mx_raw)
                    else:
                        v_min = float(mn_raw)
                        v_max = float(mx_raw)

                    if v_min <= v_max:  # Valid bounds (not all nulls)
                        if col not in row_groups[rg_id]["bounds"]:
                            row_groups[rg_id]["bounds"][col] = (v_min, v_max)
                        else:
                            prev_min, prev_max = row_groups[rg_id]["bounds"][col]
                            row_groups[rg_id]["bounds"][col] = (
                                min(prev_min, v_min),
                                max(prev_max, v_max),
                            )
                except (ValueError, TypeError):
                    pass

        sum_counts = sum(rg["count"] for rg in row_groups.values()) if row_groups else 0
        coverage_ok = (sum_counts == count) if count > 0 else True

        # Build Stage 1 wide Arrow table
        unit_ids: list[str] = []
        row_counts: list[int] = []
        col_mins: dict[str, list[Any]] = {col: [] for col in columns}
        col_maxs: dict[str, list[Any]] = {col: [] for col in columns}

        for rg_id, rg_data in sorted(row_groups.items()):
            unit_ids.append(f"rg_{rg_id}")
            row_counts.append(rg_data["count"])
            for col in columns:
                if col in rg_data["bounds"]:
                    mn_val, mx_val = rg_data["bounds"][col]
                    col_mins[col].append(mn_val)
                    col_maxs[col].append(mx_val)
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
            col_field = (
                table_schema.field(col)
                if col in table_schema.names
                else pa.field(col, pa.float64())
            )
            dtype = col_field.type
            min_name = f"{col}__min"
            max_name = f"{col}__max"
            fields.append(pa.field(min_name, dtype))
            fields.append(pa.field(max_name, dtype))
            arrays.append(pa.array(col_mins[col], type=dtype))
            arrays.append(pa.array(col_maxs[col], type=dtype))

        bounds_tbl = pa.Table.from_arrays(arrays, schema=pa.schema(fields))
        return Stage1Bounds(watermark=wm, table=bounds_tbl, coverage_ok=coverage_ok)

    def delete(self, rows: pa.Table, batch_id: str) -> CommitResult:
        con = self._get_con()
        cur_wm = self.current_watermark()
        new_version = int(cur_wm) + 1

        con.execute("BEGIN TRANSACTION")
        try:
            con.register("_aegis_del_view", rows)
            # Find non-batch_id columns to match
            match_cols = [c for c in rows.column_names if c != "_aegis_batch_id"]
            if match_cols:
                join_cond = " AND ".join([f"t.{col} = d.{col}" for col in match_cols])
                con.execute(
                    f"DELETE FROM {self.schema}.{self.table} t "
                    f"WHERE EXISTS (SELECT 1 FROM _aegis_del_view d WHERE {join_cond})"
                )
            con.unregister("_aegis_del_view")

            con.execute(
                f"UPDATE {self.meta_schema}.versions SET version = ? WHERE table_name = ?",
                [new_version, self.table],
            )
            con.execute("COMMIT")
        except Exception as e:
            con.execute("ROLLBACK")
            raise e

        batches = rows.to_batches()
        if batches:
            pass
        return CommitResult(
            new_watermark=str(new_version),
            admitted_rows=0,
            quarantined_rows=0,
            released_rows=0,
            already_committed=False,
        )

    def check_enforcement(self) -> EnforcementReport:
        """Process-level enforcement for DuckDB embedded engine (LLR-DDB-009)."""
        return EnforcementReport(
            foreign_writers_detected=False,
            scope="embedded",
            details={"engine": "duckdb", "process_id": os.getpid()},
        )

    def get_commit_metadata(self, batch_id: str) -> Mapping[str, str]:
        """Return engine-native commit metadata for batch_id per AEG-ENF-002."""
        con = self._get_con()
        res = con.execute(
            f"SELECT metadata_json FROM {self.meta_schema}.batches "
            f"WHERE table_name = ? AND batch_id = ?",
            [self.table, batch_id],
        ).fetchone()
        if res and res[0]:
            try:
                data = json.loads(res[0])
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def read_new_rows(self, since_value: object, column: str) -> pa.Table:
        """Read newly arrived rows where column > since_value for Mode M5 (AEG-MODE-005)."""
        con = self._get_con()
        tbl_exists = self._table_exists(con, self.schema, self.table)
        if not tbl_exists:
            return pa.Table.from_batches([], schema=self.initial_schema or pa.schema([]))

        safe_table = f'"{self.schema}"."{self.table}"'
        safe_col = f'"{column}"'
        if since_value is None or since_value == 0:
            query = f"SELECT * FROM {safe_table}"
            reader = con.execute(query).arrow()
        else:
            query = f"SELECT * FROM {safe_table} WHERE {safe_col} > ?"
            reader = con.execute(query, [since_value]).arrow()
        return reader.read_all()

    def delete_quarantined(self, row_ids: Sequence[str], batch_id: str = "erasure") -> int:
        if not row_ids:
            return 0
        con = self._get_con()
        q_table = f"{self.table}_quarantine"
        if not self._table_exists(con, self.quarantine_schema, q_table):
            return 0
        placeholders = ", ".join(["?"] * len(row_ids))
        con.execute(
            f"DELETE FROM {self.quarantine_schema}.{q_table} "
            f"WHERE _aegis_row_id IN ({placeholders})",
            [str(r) for r in row_ids],
        )
        return len(row_ids)

    def active_policy_metadata(self) -> tuple[Optional[str], int]:
        con = self._get_con()
        try:
            row = con.execute(
                f"SELECT policy_hash, policy_epoch FROM {self.meta_schema}.versions "
                f"WHERE table_name = ?",
                [self.table],
            ).fetchone()
            if row:
                ph = str(row[0]) if row[0] is not None else None
                ep = int(row[1]) if row[1] is not None else 1
                return ph, ep
        except Exception:
            pass
        return None, 1

    def set_active_policy_metadata(self, policy_hash: str, epoch: int) -> None:
        con = self._get_con()
        con.execute(
            f"UPDATE {self.meta_schema}.versions SET policy_hash = ?, policy_epoch = ? "
            f"WHERE table_name = ?",
            [policy_hash, int(epoch), self.table],
        )

    def replace_protected_table(
        self,
        new_table: pa.Table,
        policy_hash: str,
        epoch: int,
        batch_id: str,
    ) -> str:
        con = self._get_con()
        cur_wm = self.current_watermark()
        new_version = int(cur_wm) + 1
        tbl_to_write = new_table
        if "_aegis_policy_epoch" not in tbl_to_write.column_names:
            ep_arr = pa.array([int(epoch)] * tbl_to_write.num_rows, type=pa.int64())
            tbl_to_write = tbl_to_write.append_column(
                pa.field("_aegis_policy_epoch", pa.int64(), nullable=True), ep_arr
            )
        con.execute("BEGIN TRANSACTION")
        try:
            con.register("_aegis_migrate_tbl", tbl_to_write)
            con.execute(
                f"CREATE OR REPLACE TABLE {self.schema}.{self.table} AS "
                f"SELECT * FROM _aegis_migrate_tbl"
            )
            con.unregister("_aegis_migrate_tbl")
            con.execute(
                f"UPDATE {self.meta_schema}.versions "
                f"SET version = ?, policy_hash = ?, policy_epoch = ? WHERE table_name = ?",
                [new_version, policy_hash, int(epoch), self.table],
            )
            con.execute(
                f"INSERT INTO {self.meta_schema}.batches VALUES "
                f"(?, ?, ?, ?, 0, 0, CURRENT_TIMESTAMP, ?)",
                [
                    self.table,
                    batch_id,
                    new_version,
                    tbl_to_write.num_rows,
                    json.dumps(
                        {"policy_hash": policy_hash, "epoch": str(epoch), "migration": "true"}
                    ),
                ],
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        return str(new_version)

    def update_quarantine_rows(
        self,
        updated_batch: pa.RecordBatch,
        new_policy_hash: str,
        batch_id: str,
    ) -> int:
        if updated_batch.num_rows == 0:
            return 0
        con = self._get_con()
        q_table = f"{self.table}_quarantine"
        if not self._table_exists(con, self.quarantine_schema, q_table):
            return 0
        rids = [str(r) for r in updated_batch["_aegis_row_id"].to_pylist()]
        placeholders = ", ".join(["?"] * len(rids))
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute(
                f"DELETE FROM {self.quarantine_schema}.{q_table} "
                f"WHERE _aegis_row_id IN ({placeholders})",
                rids,
            )
            con.register("_aegis_q_upd", updated_batch)
            if self.quarantine_mode == "JSON_BLOB":
                non_audit_cols = [c for c in updated_batch.schema.names if c not in AUDIT_COLUMNS]
                audit_cols_present = [c for c in AUDIT_COLUMNS if c in updated_batch.schema.names]
                audit_cols_sql = ", ".join(audit_cols_present)
                if non_audit_cols:
                    pack_args = ", ".join(f'"{c}" := "{c}"' for c in non_audit_cols)
                    json_expr = f"to_json(struct_pack({pack_args})) AS payload_json"
                else:
                    json_expr = "to_json('{}') AS payload_json"
                select_cols = f"{audit_cols_sql}, {json_expr}" if audit_cols_sql else json_expr
                con.execute(
                    f"INSERT INTO {self.quarantine_schema}.{q_table} BY NAME "
                    f"SELECT {select_cols} FROM _aegis_q_upd"
                )
            else:
                con.execute(
                    f"INSERT INTO {self.quarantine_schema}.{q_table} BY NAME "
                    f"SELECT * FROM _aegis_q_upd"
                )
            con.unregister("_aegis_q_upd")
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        return int(updated_batch.num_rows)

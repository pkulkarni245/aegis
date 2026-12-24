"""Native Apache Iceberg storage adapter built on PyIceberg (AEG-ADP-030)."""

from __future__ import annotations

import json
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import pyarrow as pa
import pyarrow.compute as pc

from aegis.adapters.base import (
    AUDIT_COLUMNS,
    Capabilities,
    CommitResult,
    QuarantineFilter,
    StorageAdapter,
)
from aegis.exceptions import CommitConflictError, ConfigurationError, StalePolicyEpochError


def _nullable_schema(schema: pa.Schema) -> pa.Schema:
    """Return a copy of `schema` with all fields nullable for PyIceberg Arrow compatibility."""
    return pa.schema([pa.field(f.name, f.type, nullable=True) for f in schema])


def _normalize_from_iceberg(table: pa.Table) -> pa.Table:
    """Downcast PyIceberg LargeUtf8 (`large_string`) columns to standard Utf8 (`string`)."""
    new_fields = []
    new_cols = []
    changed = False
    for idx, field in enumerate(table.schema):
        if pa.types.is_large_string(field.type):
            new_fields.append(pa.field(field.name, pa.string(), nullable=field.nullable))
            new_cols.append(table.column(idx).cast(pa.string()))
            changed = True
        else:
            new_fields.append(field)
            new_cols.append(table.column(idx))
    if not changed:
        return table
    return pa.Table.from_arrays(new_cols, schema=pa.schema(new_fields))


def _cast_to_target(table: pa.Table, target_schema: pa.Schema) -> pa.Table:
    """Align Arrow table columns and types to an existing PyIceberg table Arrow schema."""
    cols = []
    for field in target_schema:
        if field.name in table.column_names:
            col = table[field.name]
            if col.type != field.type:
                col = col.cast(field.type)
            cols.append(col)
        else:
            cols.append(pa.nulls(table.num_rows, type=field.type))
    return pa.Table.from_arrays(cols, schema=target_schema)


class IcebergAdapter(StorageAdapter):
    """Apache Iceberg storage adapter supporting SQLite/REST/Glue catalogs via PyIceberg.

    Supports:
    - Snapshot & monotonic watermark CAS (`CommitConflictError`)
    - Policy hash & epoch CAS in table properties (`aegis.policy_hash`, `aegis.policy_epoch`)
    - Batch idempotency via persisted `aegis.committed_batches` property
    - Quarantine table (`<namespace>.<table>_quarantine`) with `_aegis_raw_vault` shred-on-release
    - `replace_protected_table` (`PURE_COARSENING`) and `update_quarantine_rows` (`BOUNDARY_SHIFT`)
    """

    def __init__(
        self,
        table_identifier: str,
        *,
        warehouse_path: str | Path,
        catalog_uri: Optional[str] = None,
        catalog_name: str = "aegis_iceberg",
        catalog_properties: Optional[dict[str, str]] = None,
        schema: Optional[pa.Schema] = None,
        quarantine_mode: str = "AUGMENTED",
    ) -> None:
        if "." in table_identifier:
            ns, name = table_identifier.split(".", 1)
        else:
            ns, name = "default", table_identifier
        self._namespace = ns
        self._table_name = name
        self._protected_id = f"{ns}.{name}"
        self._quarantine_id = f"{ns}.{name}_quarantine"
        self._warehouse_path = Path(warehouse_path).resolve()
        self._catalog_uri = (
            catalog_uri or f"sqlite:///{self._warehouse_path / 'iceberg_catalog.db'}"
        )
        self._catalog_name = catalog_name
        self._catalog_properties = dict(catalog_properties or {})
        self._schema = _nullable_schema(schema) if schema is not None else None
        self._quarantine_mode = quarantine_mode.upper()
        self._catalog: Any | None = None
        self._watermark_seq = 0
        self._active_policy_hash: Optional[str] = None
        self._active_policy_epoch: int = 1
        self._committed_batch_ids: set[str] = set()

    def _ensure_catalog(self) -> Any:
        if self._catalog is not None:
            return self._catalog
        try:
            from pyiceberg.catalog import load_catalog
        except ImportError as exc:
            raise ConfigurationError(
                "pyiceberg is required for IcebergAdapter; install aegis-privacy-gate[iceberg]"
            ) from exc
        self._warehouse_path.mkdir(parents=True, exist_ok=True)
        props: dict[str, Any] = {
            "type": "sql",
            "uri": self._catalog_uri,
            "warehouse": f"file://{self._warehouse_path}",
        }
        props.update(self._catalog_properties)
        self._catalog = load_catalog(self._catalog_name, **props)
        return self._catalog

    def connect(self) -> None:
        cat = self._ensure_catalog()
        try:
            cat.create_namespace_if_not_exists(self._namespace)
        except Exception:
            pass
        self._sync_properties_from_storage()

    def close(self) -> None:
        self._catalog = None

    def prepare(self) -> None:
        cat = self._ensure_catalog()
        cat.create_namespace_if_not_exists(self._namespace)
        if self._schema is not None and not cat.table_exists(self._protected_id):
            full_schema = self._schema
            if "_aegis_batch_id" not in full_schema.names:
                full_schema = full_schema.append(
                    pa.field("_aegis_batch_id", pa.string(), nullable=True)
                )
            cat.create_table(self._protected_id, schema=_nullable_schema(full_schema))
        self._sync_properties_from_storage()

    def _load_protected(self) -> Any | None:
        cat = self._ensure_catalog()
        if not cat.table_exists(self._protected_id):
            return None
        return cat.load_table(self._protected_id)

    def _load_quarantine(self) -> Any | None:
        cat = self._ensure_catalog()
        if not cat.table_exists(self._quarantine_id):
            return None
        return cat.load_table(self._quarantine_id)

    def _sync_properties_from_storage(self) -> None:
        tbl = self._load_protected()
        if tbl is None:
            return
        props = tbl.properties or {}
        if "aegis.policy_hash" in props:
            self._active_policy_hash = str(props["aegis.policy_hash"])
        if "aegis.policy_epoch" in props:
            self._active_policy_epoch = int(props["aegis.policy_epoch"])
        if "aegis.watermark" in props:
            self._watermark_seq = max(self._watermark_seq, int(props["aegis.watermark"]))
        if "aegis.committed_batches" in props:
            try:
                parsed = json.loads(str(props["aegis.committed_batches"]))
                if isinstance(parsed, list):
                    self._committed_batch_ids.update(str(x) for x in parsed)
            except Exception:
                pass

    def capabilities(self) -> Capabilities:
        return Capabilities(
            atomic_multi_table=False,
            change_feed=False,
            stage1_bounds=False,
            deletes=True,
            permission_check=False,
            row_counts=True,
            batch_id_column=True,
        )

    def describe_schema(self) -> pa.Schema:
        tbl = self._load_protected()
        if tbl is not None:
            raw = tbl.schema().as_arrow()
            return pa.schema(
                [
                    pa.field(
                        f.name,
                        pa.string() if pa.types.is_large_string(f.type) else f.type,
                        nullable=f.nullable,
                    )
                    for f in raw
                ]
            )
        if self._schema is not None:
            return self._schema
        return pa.schema([])

    def current_watermark(self) -> str:
        self._sync_properties_from_storage()
        return str(self._watermark_seq)

    def sample(self, rows: int, seed: int) -> pa.Table:
        tbl = self._load_protected()
        if tbl is None:
            return pa.Table.from_batches([], schema=self.describe_schema())
        arrow_tbl = _normalize_from_iceberg(tbl.scan().to_arrow())
        if arrow_tbl.num_rows <= rows:
            return arrow_tbl
        rng = random.Random(seed)
        return arrow_tbl.take(rng.sample(range(arrow_tbl.num_rows), rows))

    def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]:
        wm = self.current_watermark()
        tbl = self._load_protected()
        if tbl is None:
            schema = self.describe_schema()
            cols = [c for c in columns if c in schema.names]
            sub = pa.schema([schema.field(c) for c in cols])
            return wm, pa.RecordBatchReader.from_batches(sub, [])
        arrow_tbl = _normalize_from_iceberg(tbl.scan().to_arrow())
        cols = [c for c in columns if c in arrow_tbl.column_names]
        sub_tbl = arrow_tbl.select(cols)
        return wm, pa.RecordBatchReader.from_batches(sub_tbl.schema, sub_tbl.to_batches())

    def _convert_to_json_blob(self, quarantined_batch: pa.RecordBatch) -> pa.RecordBatch:
        audit_fields = [f for f in quarantined_batch.schema if f.name in AUDIT_COLUMNS]
        non_audit_cols = [c for c in quarantined_batch.schema.names if c not in AUDIT_COLUMNS]
        payloads = [
            json.dumps({col: quarantined_batch.column(col)[r].as_py() for col in non_audit_cols})
            for r in range(quarantined_batch.num_rows)
        ]
        fields = [pa.field(f.name, f.type, nullable=True) for f in audit_fields]
        fields.append(pa.field("payload_json", pa.string(), nullable=True))
        arrays = [quarantined_batch.column(f.name) for f in audit_fields]
        arrays.append(pa.array(payloads, type=pa.string()))
        return pa.RecordBatch.from_arrays(arrays, schema=pa.schema(fields))

    def _apply_release_marking(self, released_row_ids: Sequence[str], batch_id: str) -> int:
        qtbl = self._load_quarantine()
        if qtbl is None or not released_row_ids:
            return 0
        arrow_q = qtbl.scan().to_arrow()
        if arrow_q.num_rows == 0:
            return 0

        rel_set = set(released_row_ids)
        row_ids = arrow_q["_aegis_row_id"].to_pylist()
        states = arrow_q["_aegis_state"].to_pylist()
        rel_batches = arrow_q["_aegis_release_batch_id"].to_pylist()
        rel_times = arrow_q["_aegis_released_at"].to_pylist()
        has_vault = "_aegis_raw_vault" in arrow_q.column_names
        vaults = arrow_q["_aegis_raw_vault"].to_pylist() if has_vault else []

        now_dt = datetime.now(timezone.utc)
        new_states: list[Any] = []
        new_rel_batches: list[Any] = []
        new_rel_times: list[Any] = []
        new_vaults: list[Optional[str]] = []
        updated = 0

        for idx, rid in enumerate(row_ids):
            if rid in rel_set and states[idx] != "RELEASED":
                new_states.append("RELEASED")
                new_rel_batches.append(batch_id)
                new_rel_times.append(now_dt)
                if has_vault:
                    new_vaults.append(None)  # Cryptographically shred vault on release
                updated += 1
            else:
                new_states.append(states[idx])
                new_rel_batches.append(rel_batches[idx])
                new_rel_times.append(rel_times[idx])
                if has_vault:
                    new_vaults.append(vaults[idx])

        new_cols = []
        for name in arrow_q.column_names:
            if name == "_aegis_state":
                new_cols.append(pa.array(new_states, type=pa.string()))
            elif name == "_aegis_release_batch_id":
                new_cols.append(pa.array(new_rel_batches, type=pa.string()))
            elif name == "_aegis_released_at":
                new_cols.append(pa.array(new_rel_times, type=arrow_q.schema.field(name).type))
            elif name == "_aegis_raw_vault":
                new_cols.append(pa.array(new_vaults, type=pa.string()))
            else:
                new_cols.append(arrow_q[name])

        updated_tbl = _cast_to_target(
            pa.Table.from_arrays(new_cols, schema=arrow_q.schema), qtbl.schema().as_arrow()
        )
        qtbl.overwrite(updated_tbl)
        return updated

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        self._sync_properties_from_storage()
        if batch_id in self._committed_batch_ids:
            rel_cnt = self._apply_release_marking(released_row_ids or [], batch_id)
            return CommitResult(
                new_watermark=str(self._watermark_seq),
                admitted_rows=0,
                quarantined_rows=0,
                released_rows=rel_cnt,
                already_committed=True,
            )

        cur_wm = str(self._watermark_seq)
        if expected_watermark != cur_wm:
            raise CommitConflictError(
                f"Watermark mismatch: expected '{expected_watermark}', current '{cur_wm}'"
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

        cat = self._ensure_catalog()
        cat.create_namespace_if_not_exists(self._namespace)

        admitted_rows = admitted.num_rows if admitted is not None else 0
        quarantined_rows = quarantined.num_rows if quarantined is not None else 0

        # 1. Write quarantined rows first (fail-safe two-phase order)
        if quarantined is not None and quarantined.num_rows > 0:
            q_batch = (
                self._convert_to_json_blob(quarantined)
                if self._quarantine_mode == "JSON_BLOB"
                else quarantined
            )
            q_arrow = pa.Table.from_batches([q_batch])
            qtbl = self._load_quarantine()
            if qtbl is None:
                qtbl = cat.create_table(
                    self._quarantine_id, schema=_nullable_schema(q_arrow.schema)
                )
            qtbl.append(_cast_to_target(q_arrow, qtbl.schema().as_arrow()))

        # 2. Write admitted rows
        if admitted is not None and admitted.num_rows > 0:
            adm_batch = admitted
            if "_aegis_batch_id" not in adm_batch.schema.names:
                adm_batch = adm_batch.append_column(
                    pa.field("_aegis_batch_id", pa.string(), nullable=True),
                    pa.array([batch_id] * adm_batch.num_rows, type=pa.string()),
                )
            adm_arrow = pa.Table.from_batches([adm_batch])
            ptbl = self._load_protected()
            if ptbl is None:
                ptbl = cat.create_table(
                    self._protected_id, schema=_nullable_schema(adm_arrow.schema)
                )
            ptbl.append(_cast_to_target(adm_arrow, ptbl.schema().as_arrow()))

        # 3. Release & shred vault on promoted quarantine rows
        released_rows = self._apply_release_marking(released_row_ids or [], batch_id)

        # 4. Advance watermark & persist commit properties
        self._watermark_seq += 1
        self._committed_batch_ids.add(batch_id)
        ptbl = self._load_protected()
        if ptbl is not None:
            props: dict[str, str] = {
                "aegis.watermark": str(self._watermark_seq),
                "aegis.committed_batches": json.dumps(sorted(self._committed_batch_ids)),
            }
            if req_hash is not None:
                self._active_policy_hash = req_hash
                props["aegis.policy_hash"] = req_hash
            with ptbl.transaction() as tx:
                tx.set_properties(**props)

        return CommitResult(
            new_watermark=str(self._watermark_seq),
            admitted_rows=admitted_rows,
            quarantined_rows=quarantined_rows,
            released_rows=released_rows,
            already_committed=False,
        )

    def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
        qtbl = self._load_quarantine()
        if qtbl is None:
            return pa.Table.from_pylist([])
        tbl = _normalize_from_iceberg(qtbl.scan().to_arrow())
        if tbl.num_rows == 0:
            return tbl

        mask: Any = None
        if flt.policy_hash is not None and "_aegis_policy_hash" in tbl.column_names:
            mask = pc.equal(tbl["_aegis_policy_hash"], flt.policy_hash)
        if flt.state is not None and "_aegis_state" in tbl.column_names:
            m = pc.equal(tbl["_aegis_state"], flt.state)
            mask = m if mask is None else pc.and_(mask, m)
        if flt.reason is not None and "_aegis_reason" in tbl.column_names:
            m = pc.equal(tbl["_aegis_reason"], flt.reason)
            mask = m if mask is None else pc.and_(mask, m)
        if flt.class_ids is not None and "_aegis_class_id" in tbl.column_names:
            m = pc.is_in(tbl["_aegis_class_id"], value_set=pa.array(list(flt.class_ids)))
            mask = m if mask is None else pc.and_(mask, m)

        if mask is not None:
            tbl = tbl.filter(mask)
        if flt.limit is not None and tbl.num_rows > flt.limit:
            tbl = tbl.slice(0, flt.limit)
        return tbl

    def delete_quarantined(self, row_ids: Sequence[str], batch_id: str = "erasure") -> int:
        qtbl = self._load_quarantine()
        if qtbl is None or not row_ids:
            return 0
        tbl = qtbl.scan().to_arrow()
        if tbl.num_rows == 0:
            return 0
        before = tbl.num_rows
        keep_mask = pc.invert(pc.is_in(tbl["_aegis_row_id"], value_set=pa.array(list(row_ids))))
        remaining = tbl.filter(keep_mask)
        qtbl.overwrite(_cast_to_target(remaining, qtbl.schema().as_arrow()))
        return int(before - remaining.num_rows)

    def active_policy_metadata(self) -> tuple[Optional[str], int]:
        self._sync_properties_from_storage()
        return self._active_policy_hash, self._active_policy_epoch

    def set_active_policy_metadata(self, policy_hash: str, epoch: int) -> None:
        self._active_policy_hash = policy_hash
        self._active_policy_epoch = int(epoch)
        ptbl = self._load_protected()
        if ptbl is not None:
            with ptbl.transaction() as tx:
                tx.set_properties(
                    **{
                        "aegis.policy_hash": policy_hash,
                        "aegis.policy_epoch": str(int(epoch)),
                    }
                )

    def replace_protected_table(
        self,
        new_table: pa.Table,
        policy_hash: str,
        epoch: int,
        batch_id: str,
    ) -> str:
        cat = self._ensure_catalog()
        cat.create_namespace_if_not_exists(self._namespace)
        if "_aegis_batch_id" not in new_table.column_names:
            new_table = new_table.append_column(
                "_aegis_batch_id",
                pa.array([batch_id] * new_table.num_rows, type=pa.string()),
            )
        ptbl = self._load_protected()
        if ptbl is None:
            ptbl = cat.create_table(self._protected_id, schema=_nullable_schema(new_table.schema))
        else:
            # Evolve schema if new columns (e.g., _aegis_policy_epoch) appeared
            existing_names = {f.name for f in ptbl.schema().as_arrow()}
            missing = [f for f in new_table.schema if f.name not in existing_names]
            if missing:
                with ptbl.update_schema() as update:
                    for f in missing:
                        update.union_by_name(pa.schema([pa.field(f.name, f.type, nullable=True)]))
                ptbl = self._load_protected()
        assert ptbl is not None
        ptbl.overwrite(_cast_to_target(new_table, ptbl.schema().as_arrow()))
        self._watermark_seq += 1
        self._active_policy_hash = policy_hash
        self._active_policy_epoch = int(epoch)
        with ptbl.transaction() as tx:
            tx.set_properties(
                **{
                    "aegis.policy_hash": policy_hash,
                    "aegis.policy_epoch": str(int(epoch)),
                    "aegis.watermark": str(self._watermark_seq),
                }
            )
        return str(self._watermark_seq)

    def update_quarantine_rows(
        self,
        updated_batch: pa.RecordBatch,
        new_policy_hash: str,
        batch_id: str,
    ) -> int:
        qtbl = self._load_quarantine()
        if qtbl is None or updated_batch.num_rows == 0:
            return 0
        existing = qtbl.scan().to_arrow()
        if existing.num_rows == 0:
            return 0

        upd_tbl = pa.Table.from_batches([updated_batch])
        upd_ids = set(upd_tbl["_aegis_row_id"].to_pylist())
        keep_mask = pc.invert(
            pc.is_in(existing["_aegis_row_id"], value_set=pa.array(list(upd_ids)))
        )
        untouched = existing.filter(keep_mask)

        target_schema = qtbl.schema().as_arrow()
        merged = pa.concat_tables(
            [_cast_to_target(untouched, target_schema), _cast_to_target(upd_tbl, target_schema)]
        )
        qtbl.overwrite(merged)
        return int(updated_batch.num_rows)

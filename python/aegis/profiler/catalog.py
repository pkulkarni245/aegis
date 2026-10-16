"""Catalog and schema metadata extraction for the Aegis Profiler (AEG-PRO-001)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

import pyarrow as pa

if TYPE_CHECKING:
    from aegis.adapters.base import StorageAdapter

_TAG_REGEX = re.compile(r"aegis:(qi|id|identifier|op|operational|sensitive)", re.IGNORECASE)


@dataclass(frozen=True)
class CatalogColumn:
    """Catalog metadata for a single column."""

    name: str
    arrow_type: pa.DataType
    nullable: bool
    comment: Optional[str] = None
    aegis_tag: Optional[str] = None


def parse_aegis_tag(comment: Optional[str]) -> Optional[str]:
    """Parse aegis:tag directive from a column comment or description."""
    if not comment:
        return None
    match = _TAG_REGEX.search(comment)
    if not match:
        return None
    tag = match.group(1).lower()
    if tag in ("id", "identifier"):
        return "id"
    if tag in ("op", "operational"):
        return "op"
    return tag


def inspect_catalog(adapter: StorageAdapter) -> list[CatalogColumn]:
    """Extract catalog metadata and column comments from adapter."""
    schema = adapter.describe_schema()
    comments: dict[str, str] = {}

    # 1. Try extracting comments from DuckDB catalog if adapter has DuckDB connection
    get_con = getattr(adapter, "_get_con", None)
    table_name = getattr(adapter, "table", None)
    schema_name = getattr(adapter, "schema", "main")
    if callable(get_con) and table_name:
        try:
            con = get_con().cursor()
            rows = con.execute(
                "SELECT column_name, comment FROM duckdb_columns() "
                "WHERE schema_name = ? AND table_name = ?",
                [schema_name, table_name],
            ).fetchall()
            for c_name, c_cmt in rows:
                if c_cmt:
                    comments[str(c_name)] = str(c_cmt)
        except Exception:
            pass

    columns: list[CatalogColumn] = []
    for field in schema:
        name = field.name
        cmt = comments.get(name)

        # 2. Check Arrow field metadata if no comment found from DuckDB
        if cmt is None and field.metadata:
            for k, v in field.metadata.items():
                k_str = k.decode("utf-8", errors="ignore").lower()
                if k_str in ("comment", "description", "aegis", "aegis_tag"):
                    cmt = v.decode("utf-8", errors="ignore")
                    break

        tag = parse_aegis_tag(cmt)
        columns.append(
            CatalogColumn(
                name=name,
                arrow_type=field.type,
                nullable=field.nullable,
                comment=cmt,
                aegis_tag=tag,
            )
        )

    return columns

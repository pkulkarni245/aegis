"""Quarantine-rate estimation, coarsening suggestions, and report generation.

Covers AEG-PRO-004..008 and AEG-MODE-003.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import duckdb

if TYPE_CHECKING:
    from aegis.profiler.classify import ColumnClassification

DISCLAIMER = (
    "Aegis does not claim or guarantee compliance with HIPAA Safe Harbor or "
    "Expert Determination standards. Safe Harbor identifier categories are "
    "used solely as heuristic classification signals."
)


@dataclass(frozen=True)
class CoarseningSuggestion:
    """Quarantine reduction suggestion under one-step-coarser generalization (AEG-MODE-003)."""

    column: str
    expression: str
    description: str
    projected_quarantine_rate: float
    rate_reduction: float


@dataclass(frozen=True)
class ProfileReport:
    """Complete profiling report."""

    table_name: str
    total_rows: int
    sampled_rows: int
    k: int
    subject_model: str
    entity_key: Optional[str]
    estimate_method: str  # "full" or "sample"
    projected_quarantine_rate: float
    classifications: list[dict[str, Any]]
    cliques: list[list[str]]
    coarsening_suggestions: list[dict[str, Any]]
    disclaimer: str = DISCLAIMER

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _build_coarsening_expression(col_name: str, aegis_type: str) -> tuple[str, str]:
    """Return (SQL expression, description) for one-step-coarser generalization (LLR-PRO-004)."""
    quoted = f'"{col_name}"'
    quoted = f'"{col_name}"'
    if aegis_type in ("integer", "float", "decimal"):
        expr = f"CAST(FLOOR(CAST({quoted} AS DOUBLE) / 5.0) * 5.0 AS BIGINT)"
        return expr, "5-unit bins (floor(v / 5) * 5)"
    if aegis_type in ("date", "timestamp"):
        expr = f"date_trunc('month', CAST({quoted} AS DATE))"
        return expr, "month truncation (date_trunc('month', v))"
    if re.search(r"(zip|postal)", col_name, re.IGNORECASE):
        return f"left(CAST({quoted} AS VARCHAR), 3)", "3-digit prefix (left(v, 3))"
    # General string fallback
    return f"left(CAST({quoted} AS VARCHAR), 3)", "3-character prefix"


def estimate_quarantine_rate(
    con: duckdb.DuckDBPyConnection,
    table_view: str,
    qi_columns: list[str],
    k: int,
    subject_model: str = "EVENT",
    entity_key: Optional[str] = None,
    column_replacements: Optional[dict[str, str]] = None,
) -> float:
    """Compute quarantine rate using DuckDB GROUP BY per LLR-PRO-004."""
    if not qi_columns:
        return 0.0

    replacements = column_replacements or {}
    select_items = []
    for c in qi_columns:
        if c in replacements:
            select_items.append(f'{replacements[c]} AS "{c}"')
        else:
            select_items.append(f'"{c}"')

    select_str = ", ".join(select_items)

    if subject_model == "ENTITY" and entity_key:
        inner_query = (
            f'SELECT {select_str}, count(DISTINCT "{entity_key}") AS c, count(*) AS num_rows '
            f"FROM {table_view} GROUP BY ALL"
        )
    else:
        inner_query = (
            f"SELECT {select_str}, count(*) AS c, count(*) AS num_rows "
            f"FROM {table_view} GROUP BY ALL"
        )

    query = (
        f"SELECT CAST(COALESCE(sum(num_rows) FILTER (WHERE c < {k}), 0) AS DOUBLE) / "
        f"NULLIF(sum(num_rows), 0) FROM ({inner_query})"
    )

    try:
        res = con.execute(query).fetchone()
        if res and res[0] is not None:
            return float(res[0])
        return 0.0
    except Exception as exc:
        from aegis.exceptions import ProfilerError

        raise ProfilerError(f"Failed to estimate quarantine rate: {exc}") from exc


def compute_coarsening_suggestions(
    con: duckdb.DuckDBPyConnection,
    table_view: str,
    qi_classifications: list[ColumnClassification],
    base_quarantine_rate: float,
    k: int,
    subject_model: str = "EVENT",
    entity_key: Optional[str] = None,
) -> list[CoarseningSuggestion]:
    """Compute coarsening suggestions for each QI column (AEG-MODE-003, LLR-PRO-004)."""
    qi_cols = [c.name for c in qi_classifications]
    suggestions: list[CoarseningSuggestion] = []

    for qi in qi_classifications:
        a_type = qi.aegis_type or "string"
        sql_expr, desc = _build_coarsening_expression(qi.name, a_type)
        new_rate = estimate_quarantine_rate(
            con,
            table_view,
            qi_cols,
            k=k,
            subject_model=subject_model,
            entity_key=entity_key,
            column_replacements={qi.name: sql_expr},
        )
        reduction = max(0.0, base_quarantine_rate - new_rate)
        suggestions.append(
            CoarseningSuggestion(
                column=qi.name,
                expression=sql_expr,
                description=desc,
                projected_quarantine_rate=new_rate,
                rate_reduction=reduction,
            )
        )

    # Sort suggestions by greatest quarantine reduction
    suggestions.sort(key=lambda s: s.rate_reduction, reverse=True)
    return suggestions


def generate_draft_policy(
    table_name: str,
    adapter_name: str,
    classifications: list[ColumnClassification],
    cliques: list[list[str]],
    subject_model: str = "EVENT",
    entity_key: Optional[str] = None,
    k: int = 5,
) -> dict[str, Any]:
    """Generate draft policy dictionary per AEG-PRO-002, AEG-PRO-004, and AEG-PRO-006."""
    qi_list: list[dict[str, Any]] = []
    id_list: list[dict[str, Any]] = []
    op_list: list[str] = []
    sens_list: list[str] = []

    for c in classifications:
        if c.category == "QI":
            entry: dict[str, Any] = {"column": c.name, "type": c.aegis_type or "string"}
            if c.normalize:
                entry["normalize"] = c.normalize
            qi_list.append(entry)
        elif c.category == "IDENTIFIER":
            id_entry: dict[str, Any] = {
                "column": c.name,
                "form": c.identifier_form or "RAW",
            }
            if c.is_subject:
                id_entry["subject"] = True
            id_list.append(id_entry)
        elif c.category == "OPERATIONAL":
            op_list.append(c.name)
        elif c.category == "SENSITIVE":
            sens_list.append(c.name)

    # Select primary anchors from QIs
    anchors: list[str] = []
    for qi in qi_list:
        if qi["column"] in ("age", "zip", "zip_code", "birth_date"):
            anchors.append(qi["column"])
    if not anchors and qi_list:
        anchors.append(qi_list[0]["column"])

    policy: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "draft",
        "table": {"adapter": adapter_name, "name": table_name},
        "integration_mode": "SDK",
        "mode": "SHADOW",
        "enforcement": {
            "approved_by": None,
            "approved_at": None,
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": subject_model,
        "quasi_identifiers": qi_list,
        "anchors": anchors,
        "identifiers": id_list,
        "operational_columns": op_list,
        "sensitive_columns": sens_list,
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "namespace": "quarantine",
            "retention_days": 30,
        },
        "stage1": {
            "enabled": True,
            "cliques": cliques,
        },
    }

    if subject_model == "ENTITY" and entity_key:
        policy["entity_key"] = entity_key
    elif subject_model == "EVENT":
        policy["event_attestation"] = {
            "attested_by": "[PENDING_STEWARD_ATTESTATION]",
            "attested_at": "1970-01-01T00:00:00Z",
            "reason": "[PENDING_STEWARD_ATTESTATION]",
        }

    return policy


def write_json_file(path: Path | str, data: dict[str, Any], mode: int = 0o600) -> Path:
    """Write dictionary to JSON file with mode 0600 (LLR-PRO-005)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(str(target), flags, mode)
    with open(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return target

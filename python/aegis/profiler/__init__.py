"""Aegis Profiler package (AEG-PRO-001..008, AEG-MODE-003, LLR-PRO-001..005)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import duckdb

from aegis.profiler.catalog import CatalogColumn, inspect_catalog
from aegis.profiler.classify import (
    ColumnClassification,
    classify_column,
    classify_table,
)
from aegis.profiler.cliques import compute_clique_cover, is_stage1_eligible
from aegis.profiler.report import (
    CoarseningSuggestion,
    ProfileReport,
    compute_coarsening_suggestions,
    estimate_quarantine_rate,
    generate_draft_policy,
    write_json_file,
)
from aegis.profiler.sample import ColumnSampleStats, collect_sample, compute_sample_stats

if TYPE_CHECKING:
    from aegis.adapters.base import StorageAdapter


@dataclass(frozen=True)
class ProfileResult:
    """Result of profiler execution."""

    policy: dict[str, Any]
    report: ProfileReport


def profile(
    adapter: StorageAdapter,
    *,
    sample_size: int = 10_000,
    seed: int = 42,
    k: int = 5,
    estimate_mode: str = "full",
    max_full_estimate_rows: int = 1_000_000,
    policy_path: Optional[Path | str] = None,
    report_path: Optional[Path | str] = None,
) -> ProfileResult:
    """Profile data source, classify columns, compute cliques and estimates (AEG-PRO-001)."""
    # 1. Catalog inspection
    catalogs = inspect_catalog(adapter)
    schema = adapter.describe_schema()

    # 2. Collect data sample
    sample_table = collect_sample(adapter, sample_size=sample_size, seed=seed)
    sampled_rows = sample_table.num_rows

    # 3. Compute sample statistics
    stats = compute_sample_stats(sample_table)

    # 4. Classify columns and determine subject model (AEG-PRO-003, AEG-PRO-006)
    classifications, subject_model, entity_key = classify_table(
        catalogs, stats, sample_table
    )

    # 5. Propose Stage 1 cliques (AEG-PRO-007, AEG-SPA-003)
    qi_classifications = [c for c in classifications if c.category == "QI"]
    eligible_qis = [
        c.name for c in qi_classifications if is_stage1_eligible(schema.field(c.name).type)
    ]
    cliques = compute_clique_cover(eligible_qis, sample_table)

    # 6. Quarantine rate estimation & coarsening suggestions (LLR-PRO-001, LLR-PRO-004)
    con = duckdb.connect()
    actual_method = "sample"
    total_rows = sampled_rows

    if estimate_mode == "full":
        try:
            req_cols = [
                c.name for c in classifications if c.category in ("QI", "IDENTIFIER")
            ]
            _, reader = adapter.open_snapshot(req_cols)
            full_table = reader.read_all()
            total_rows = full_table.num_rows
            con.register("_eval_tbl", full_table)
            actual_method = "full"
        except Exception:
            con.register("_eval_tbl", sample_table)
            actual_method = "sample"
    else:
        con.register("_eval_tbl", sample_table)
        actual_method = "sample"

    qi_names = [c.name for c in qi_classifications]
    projected_rate = estimate_quarantine_rate(
        con,
        "_eval_tbl",
        qi_names,
        k=k,
        subject_model=subject_model,
        entity_key=entity_key,
    )

    suggestions = compute_coarsening_suggestions(
        con,
        "_eval_tbl",
        qi_classifications,
        projected_rate,
        k=k,
        subject_model=subject_model,
        entity_key=entity_key,
    )

    # 7. Generate draft policy (AEG-PRO-002, AEG-PRO-004)
    table_name = getattr(adapter, "table", "table")
    cls_name = adapter.__class__.__name__.lower()
    if "duckdb" in cls_name:
        adapter_name = "duckdb"
    elif "memory" in cls_name:
        adapter_name = "memory"
    elif "delta" in cls_name:
        adapter_name = "delta"
    elif "iceberg" in cls_name:
        adapter_name = "iceberg"
    elif "oracle" in cls_name:
        adapter_name = "oracle"
    else:
        adapter_name = "memory"

    draft_policy = generate_draft_policy(
        table_name=table_name,
        adapter_name=adapter_name,
        classifications=classifications,
        cliques=cliques,
        subject_model=subject_model,
        entity_key=entity_key,
        k=k,
    )

    # 8. Assemble report
    report = ProfileReport(
        table_name=table_name,
        total_rows=total_rows,
        sampled_rows=sampled_rows,
        k=k,
        subject_model=subject_model,
        entity_key=entity_key,
        estimate_method=actual_method,
        projected_quarantine_rate=projected_rate,
        classifications=[
            {
                "column": c.name,
                "category": c.category,
                "reason": c.reason,
                "aegis_type": c.aegis_type,
                "identifier_form": c.identifier_form,
                "is_subject": c.is_subject,
            }
            for c in classifications
        ],
        cliques=cliques,
        coarsening_suggestions=[
            {
                "column": s.column,
                "expression": s.expression,
                "description": s.description,
                "projected_quarantine_rate": s.projected_quarantine_rate,
                "rate_reduction": s.rate_reduction,
            }
            for s in suggestions
        ],
    )

    # 9. Write outputs if paths specified (LLR-PRO-005)
    if policy_path:
        write_json_file(policy_path, draft_policy)
    if report_path:
        write_json_file(report_path, report.to_dict())

    return ProfileResult(policy=draft_policy, report=report)


__all__ = [
    "CatalogColumn",
    "CliqueInfo",
    "CoarseningSuggestion",
    "ColumnClassification",
    "ColumnSampleStats",
    "ProfileReport",
    "ProfileResult",
    "classify_column",
    "classify_table",
    "collect_sample",
    "compute_clique_cover",
    "compute_coarsening_suggestions",
    "compute_sample_stats",
    "estimate_quarantine_rate",
    "generate_draft_policy",
    "inspect_catalog",
    "is_stage1_eligible",
    "profile",
    "write_json_file",
]

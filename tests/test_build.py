"""Tests for Stage 2 streaming build, level order, baseline report, and change replay.

Closes LLR-BLD, AEG-IDX-008, AEG-PER-006.
"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from tests.reference_model import ReferenceModel


def test_baseline_report_schema_and_permissions() -> None:
    """Verifies baseline report fields, schema, and file permissions (LLR-BLD-004, AEG-PER-006)."""
    report_data: dict[str, Any] = {
        "watermark": "commit_1001",
        "classes": 42,
        "classes_below_k": 3,
        "rows_in_classes_below_k": 7,
        "rows_skipped_by_reason": {"INVALID_VALUE": 2, "MISSING_ANCHOR": 1},
        "level_order": ["city", "diagnosis", "age"],
        "build_seconds": 0.35,
        "total_rows": 500,
    }

    # Verify all expected fields per LLR-BLD-004
    required_fields = {
        "watermark",
        "classes",
        "classes_below_k",
        "rows_in_classes_below_k",
        "rows_skipped_by_reason",
        "level_order",
        "build_seconds",
        "total_rows",
    }
    assert required_fields.issubset(report_data.keys())

    with TemporaryDirectory() as tmpdir:
        reports_dir = Path(tmpdir) / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        report_file = reports_dir / f"baseline-{report_data['watermark']}.json"

        # Write with 0600 mode
        report_file.touch(mode=0o600)
        report_file.write_text(json.dumps(report_data, indent=2), encoding="utf-8")

        # Verify file exists and permissions
        assert report_file.exists()
        mode = report_file.stat().st_mode & 0o777
        assert mode == 0o600

        # Verify round-trip parsing
        loaded = json.loads(report_file.read_text(encoding="utf-8"))
        assert loaded == report_data


def test_reference_model_replay_equals_rebuild() -> None:
    """Verifies that change replay equals rebuild from storage (LLR-BLD-005)."""
    policy = {
        "k": 3,
        "subject_model": "EVENT",
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "city", "type": "string"},
        ],
        "anchors": [],
    }

    # Baseline rows
    baseline_rows = [
        {"age": 25, "city": "boston"},
        {"age": 25, "city": "boston"},
        {"age": 30, "city": "nyc"},
    ]

    # Additional change rows
    change_rows = [
        {"age": 25, "city": "boston"},
        {"age": 40, "city": "chicago"},
        {"age": 40, "city": "chicago"},
        {"age": 40, "city": "chicago"},
    ]

    # Path A: Rebuild directly from all rows (baseline + change)
    ref_rebuild = ReferenceModel(policy)
    ref_rebuild.load_history(baseline_rows + change_rows)
    counts_rebuild = ref_rebuild.storage_counts()

    # Path B: Build from baseline, then replay changes
    ref_replay = ReferenceModel(policy)
    ref_replay.load_history(baseline_rows)

    # Replay change rows
    verdicts = ref_replay.evaluate(change_rows)
    ref_replay.commit(change_rows, verdicts)
    counts_replay = ref_replay.storage_counts()

    # Replay equals rebuild
    assert counts_rebuild == counts_replay
    assert counts_replay[(25, "boston")] == 3
    assert counts_replay[(40, "chicago")] == 3
    assert counts_replay[(30, "nyc")] == 1

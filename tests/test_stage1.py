"""Tests for Stage 1 Spatial Void Gate (AEG-SPA, LLR-S1-001..042)."""

from __future__ import annotations

from typing import Any

from tests.reference_model import ReferenceModel


def test_scenario_s15_cartesian_spoof_reference_model() -> None:
    """S15: Cartesian spoof: point inside row group's Morton interval but outside its box.

    Refine step proves void.
    """
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "hours_per_week", "type": "integer"},
        ],
        "stage1": {
            "enabled": True,
            "cliques": [["age", "hours_per_week"]],
        },
    }
    ref = ReferenceModel(policy)

    # Unit box bounds: age in [20, 30], hours_per_week in [35, 45]
    bounds = [
        {
            "unit_id": "file_1.parquet",
            "age_min": 20,
            "age_max": 30,
            "hours_per_week_min": 35,
            "hours_per_week_max": 45,
        }
    ]

    # Point inside the box: (25, 40)
    assert not ref._stage1_proves_void((25, 40), bounds)

    # Point outside the box: (35, 40) -> age 35 > 30
    # In Cartesian space, outside the box! Proves void!
    assert ref._stage1_proves_void((35, 40), bounds)

    # Batch with point outside the box and count < k (candidate count = 1 < k=5):
    # Stage 1 proves void -> quarantined with BELOW_K without Stage 2 lookup!
    batch = [{"age": 35, "hours_per_week": 40}]
    verdicts = ref.evaluate(batch, bounds=bounds)
    assert len(verdicts) == 1
    assert verdicts[0] == ("QUARANTINE", "BELOW_K")


def test_stale_bounds_skipped() -> None:
    """LLR-S1-002: Bounds with coverage_ok=False or missing bounds are skipped."""
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
        ],
        "stage1": {
            "enabled": True,
            "cliques": [["age"]],
        },
    }
    ref = ReferenceModel(policy)

    # When bounds is None or empty -> Stage 1 does not prove void
    assert not ref._stage1_proves_void((99,), None)
    assert not ref._stage1_proves_void((99,), [])

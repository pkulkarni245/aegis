"""Tests for aegis._core PyO3 bindings and stubs (Task T13)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from aegis._core import Engine, normalize_for_tests, validate_policy
from aegis.exceptions import (
    BatchRejectedError,
    PolicyValidationError,
    SchemaMismatchError,
)


@pytest.fixture
def valid_policy_dict() -> dict[str, Any]:
    return {
        "policy_version": "1.0.0",
        "status": "approved",
        "table": {"adapter": "memory", "name": "events_table"},
        "mode": "ENFORCE",
        "enforcement": {
            "approved_by": "auditor@example.com",
            "approved_at": "2026-10-15T12:00:00Z",
            "strict_enforcement": True,
        },
        "integration_mode": "SDK",
        "k": 2,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "auditor@example.com",
            "attested_at": "2026-10-15T12:00:00Z",
            "reason": "Test event attestation",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {
                "column": "zip",
                "type": "string",
                "normalize": {"case": "fold", "zero_pad": 5},
            },
        ],
        "anchors": ["age"],
        "stage1": {
            "enabled": True,
            "cliques": [["age"]],
        },
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
    }


@pytest.fixture
def valid_policy_json(valid_policy_dict: dict[str, Any]) -> str:
    return json.dumps(valid_policy_dict)


def test_validate_policy(valid_policy_json: str) -> None:
    # Valid policy returns empty errors
    errors = validate_policy(valid_policy_json)
    assert errors == []

    # Invalid policy (k=1)
    invalid_policy = {"k": 1, "subject_model": "EVENT"}
    errors = validate_policy(json.dumps(invalid_policy))
    assert len(errors) > 0


def test_normalize_for_tests(valid_policy_json: str) -> None:
    arr = pa.array(["90210", "123", "45"])
    norm = normalize_for_tests(valid_policy_json, "zip", arr)
    assert isinstance(norm, pa.Array)
    assert norm.to_pylist() == ["90210", "00123", "00045"]


def test_engine_initialization_and_metadata(valid_policy_json: str) -> None:
    audit_key = b"0123456789abcdef0123456789abcdef"
    spool_key = b"0123456789abcdef0123456789abcdef"
    engine = Engine(
        valid_policy_json,
        audit_key=audit_key,
        spool_key=spool_key,
        spool_key_id="k-primary",
    )

    # Initial state
    assert engine.watermark() == ""
    assert engine.sequence() == 0
    assert engine.degraded() is None

    # Degraded mode toggle
    engine.enter_degraded("upstream lag")
    assert engine.degraded() == "upstream lag"
    engine.leave_degraded()
    assert engine.degraded() is None

    # Hashes and metrics
    ph = engine.policy_hash()
    assert isinstance(ph, str) and len(ph) == 64
    ss = engine.schema_signature()
    assert isinstance(ss, str) and len(ss) == 64

    metrics = engine.metrics()
    assert isinstance(metrics, dict)
    assert "aegis_rows_evaluated_total" in metrics

    assert engine.memory_bytes() > 0


def test_engine_build_feed_finish(valid_policy_json: str) -> None:
    engine = Engine(valid_policy_json, audit_key=None, spool_key=None, spool_key_id=None)

    engine.build_begin("wm-100")
    batch = pa.RecordBatch.from_arrays(
        [pa.array([25, 25, 30]), pa.array(["10001", "10001", "90001"])],
        names=["age", "zip"],
    )
    engine.build_feed(batch)
    report = engine.build_finish()

    assert report["watermark"] == "wm-100"
    assert report["classes"] == 2
    assert engine.watermark() == "wm-100"


def test_engine_evaluate_and_apply(valid_policy_json: str) -> None:
    audit_key = b"0123456789abcdef0123456789abcdef"
    engine = Engine(valid_policy_json, audit_key=audit_key, spool_key=None, spool_key_id=None)

    # Baseline: class (25, "10001") count = 1; class (30, "90001") count = 2
    engine.build_begin("wm-0")
    batch_base = pa.RecordBatch.from_arrays(
        [pa.array([25, 30, 30]), pa.array(["10001", "90001", "90001"])],
        names=["age", "zip"],
    )
    engine.build_feed(batch_base)
    engine.build_finish()

    # Stream batch:
    # row 0: age 25, zip "10001" -> (1 in base + 1 in batch = 2 >= k=2) -> ADMITTED
    # row 1: age 30, zip "90001" -> (2 in base >= k=2) -> ADMITTED
    # row 2: age 99, zip "00000" -> (0 in base + 1 in batch < 2) -> QUARANTINED (BELOW_K)
    stream_batch = pa.RecordBatch.from_arrays(
        [pa.array([25, 30, 99]), pa.array(["10001", "90001", "00000"])],
        names=["age", "zip"],
    )

    plan = engine.evaluate(stream_batch, "b-1", batch_id_column=False)
    assert plan.batch_id == "b-1"
    assert plan.base_watermark == "wm-0"
    assert plan.verdict == "PARTIAL"

    assert isinstance(plan.row_verdicts, pa.DictionaryArray)
    assert isinstance(plan.row_reasons, pa.DictionaryArray)

    verdicts = [str(x) for x in plan.row_verdicts.to_pylist()]
    reasons = [str(x) for x in plan.row_reasons.to_pylist()]
    assert verdicts == ["ADMITTED", "ADMITTED", "QUARANTINED"]
    assert reasons[2] == "BELOW_K"

    assert plan.admitted is not None
    assert plan.admitted.num_rows == 2
    assert plan.quarantined is not None
    assert plan.quarantined.num_rows == 1
    assert plan.spooled is None

    assert plan.counts["admitted"] == 2
    assert plan.counts["quarantined"] == 1
    assert plan.counts["spooled"] == 0
    assert plan.elapsed_seconds >= 0.0

    # Validate plan against current watermark
    engine.validate_plan(plan)

    # Apply plan
    cand_class_ids = engine.apply(plan, "wm-1")
    assert isinstance(cand_class_ids, list)
    assert len(cand_class_ids) == 0  # No previous quarantined classes released
    assert engine.watermark() == "wm-1"
    assert engine.sequence() == 1


def test_quarantine_load_and_release_ready(valid_policy_json: str) -> None:
    audit_key = b"0123456789abcdef0123456789abcdef"
    engine = Engine(valid_policy_json, audit_key=audit_key, spool_key=None, spool_key_id=None)
    engine.build_begin("wm-0")
    engine.build_finish()

    # 1. Test quarantine_load directly
    quarantine_batch = pa.RecordBatch.from_arrays(
        [pa.array(["class-001"]), pa.array(["row-abc"])],
        names=["_aegis_class_id", "_aegis_row_id"],
    )
    loaded = engine.quarantine_load(quarantine_batch)
    assert loaded == 1

    # 2. Stream batch with single row below k -> quarantined
    batch = pa.RecordBatch.from_arrays(
        [pa.array([88]), pa.array(["99999"])],
        names=["age", "zip"],
    )
    plan = engine.evaluate(batch, "b-1", batch_id_column=False)
    engine.apply(plan, "wm-1")

    # 3. Stream another batch with 2 rows of the same class -> ADMITTED
    batch2 = pa.RecordBatch.from_arrays(
        [pa.array([88, 88]), pa.array(["99999", "99999"])],
        names=["age", "zip"],
    )
    plan2 = engine.evaluate(batch2, "b-2", batch_id_column=False)
    assert plan2.verdict == "APPROVED"
    cands = engine.apply(plan2, "wm-2")
    assert len(cands) == 1

    # Now class count reached k=2, so release_ready should return it
    ready = engine.release_ready(cands)
    assert ready == cands


def test_morton_sort_indices(valid_policy_json: str) -> None:
    engine = Engine(valid_policy_json, audit_key=None, spool_key=None, spool_key_id=None)
    batch = pa.RecordBatch.from_arrays(
        [pa.array([30, 20, 40, 10]), pa.array(["11111", "22222", "33333", "44444"])],
        names=["age", "zip"],
    )
    indices = engine.morton_sort_indices(batch)
    assert len(indices) == 4
    assert sorted(indices) == [0, 1, 2, 3]


def test_stage1_bounds_and_status(valid_policy_json: str) -> None:
    engine = Engine(valid_policy_json, audit_key=None, spool_key=None, spool_key_id=None)
    # Stage 1 bounds record batch: columns unit_id, column, min_f64, max_f64, min_i64, max_i64
    bounds_batch = pa.RecordBatch.from_arrays(
        [
            pa.array(["u0", "u0"]),
            pa.array(["age", "age"]),
            pa.array([0.0, 0.0]),
            pa.array([0.0, 0.0]),
            pa.array([10, 50]),
            pa.array([49, 100]),
        ],
        names=["unit_id", "column", "min_f64", "max_f64", "min_i64", "max_i64"],
    )
    engine.set_stage1_bounds("wm-1", bounds_batch, coverage_ok=True)
    status = engine.stage1_status()
    assert isinstance(status, dict)
    assert status["enabled"] is True
    assert status["fresh"] is True
    assert status["units_count"] == 2
    assert status["cliques_count"] == 1


def test_spool_write_and_read(valid_policy_json: str, tmp_path: Path) -> None:
    spool_key = b"0123456789abcdef0123456789abcdef"
    engine = Engine(
        valid_policy_json,
        audit_key=None,
        spool_key=spool_key,
        spool_key_id="k-spool-01",
    )

    batch = pa.RecordBatch.from_arrays(
        [pa.array([25, 30]), pa.array(["10001", "90001"])],
        names=["age", "zip"],
    )

    path = engine.spool_write(str(tmp_path), batch, "spool-batch-1", "MEMORY_PRESSURE")
    assert Path(path).exists()

    header, tbl = engine.spool_read(path)
    assert header["batch_id"] == "spool-batch-1"
    assert header["reason"] == "MEMORY_PRESSURE"
    assert tbl.num_rows == 2
    assert tbl.column_names == ["age", "zip"]


def test_snapshot_write_and_load(valid_policy_json: str, tmp_path: Path) -> None:
    audit_key = b"0123456789abcdef0123456789abcdef"
    engine = Engine(valid_policy_json, audit_key=audit_key, spool_key=None, spool_key_id=None)
    engine.build_begin("wm-snap-0")
    batch = pa.RecordBatch.from_arrays(
        [pa.array([25, 25, 30]), pa.array(["10001", "10001", "90001"])],
        names=["age", "zip"],
    )
    engine.build_feed(batch)
    engine.build_finish()

    snap_file = tmp_path / "snapshot.aegis"
    info = engine.write_snapshot(str(snap_file))
    assert info["watermark"] == "wm-snap-0"
    assert info["classes"] == 2

    # Static read header
    hdr = Engine.read_snapshot_header(str(snap_file))
    assert hdr["watermark"] == "wm-snap-0"
    assert hdr["classes"] == 2

    # Load in new engine
    engine2 = Engine(valid_policy_json, audit_key=audit_key, spool_key=None, spool_key_id=None)
    engine2.load_snapshot(str(snap_file))
    assert engine2.watermark() == "wm-snap-0"


def test_zero_copy_pycapsule_interface(valid_policy_json: str) -> None:
    engine = Engine(valid_policy_json, audit_key=None, spool_key=None, spool_key_id=None)
    engine.build_begin("wm-pycapsule")

    # Table exportable
    tbl = pa.Table.from_arrays(
        [pa.array([40, 40]), pa.array(["12345", "12345"])],
        names=["age", "zip"],
    )
    assert hasattr(tbl, "__arrow_c_array__") or hasattr(tbl, "__arrow_c_stream__")
    engine.build_feed(tbl)
    report = engine.build_finish()
    assert report["classes"] == 1

    # Evaluate table directly via PyCapsule
    plan = engine.evaluate(tbl, "b-capsule", batch_id_column=False)
    assert plan.counts["admitted"] == 2


def test_error_mappings(valid_policy_dict: dict[str, Any], valid_policy_json: str) -> None:
    # 1. PolicyValidationError on invalid policy
    with pytest.raises(PolicyValidationError):
        Engine("{}", audit_key=None, spool_key=None, spool_key_id=None)

    # 2. SchemaMismatchError when evaluating batch with missing QI column
    engine = Engine(valid_policy_json, audit_key=None, spool_key=None, spool_key_id=None)
    engine.build_begin("wm-0")
    engine.build_finish()

    bad_batch = pa.RecordBatch.from_arrays(
        [pa.array([25])],
        names=["age"],  # missing 'zip'
    )
    with pytest.raises(SchemaMismatchError) as exc_info:
        engine.evaluate(bad_batch, "b-bad", batch_id_column=False)
    assert exc_info.value.column == "zip"

    # 3. BatchRejectedError when transaction_mode is ALL_OR_NOTHING
    # and all_or_nothing_action is REJECT
    reject_policy = dict(valid_policy_dict)
    reject_policy["transaction_mode"] = "ALL_OR_NOTHING"
    reject_policy["all_or_nothing_action"] = "REJECT"
    engine_rej = Engine(
        json.dumps(reject_policy),
        audit_key=None,
        spool_key=None,
        spool_key_id=None,
    )
    engine_rej.build_begin("wm-0")
    engine_rej.build_finish()

    # Batch with 1 row (below k=2)
    single_batch = pa.RecordBatch.from_arrays(
        [pa.array([99]), pa.array(["00000"])],
        names=["age", "zip"],
    )
    with pytest.raises(BatchRejectedError):
        engine_rej.evaluate(single_batch, "b-rej", batch_id_column=False)

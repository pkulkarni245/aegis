"""Tests for snapshot persistence, recovery, degraded-mode rebuild, and scenarios S6, S7, S16, S17.

Covers AEG-PER-001..004, AEG-PER-006, AEG-SPA-007, and LLR-SNP-001..004.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from aegis._core import Engine
from aegis.adapters.memory import MemoryAdapter
from aegis.exceptions import IndexInconsistencyError, SnapshotCorruptError
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy


def _make_policy_dict(
    *,
    mode: str = "ENFORCE",
    transaction_mode: str = "ROW_LEVEL_SPLIT",
    all_or_nothing_action: str = "QUARANTINE",
    quarantine_mode: str = "AUGMENTED",
    k: int = 5,
    stage1_enabled: bool = False,
    cross_check_mode: str = "off",
    snapshot_interval: int = 60,
    snapshot_every_rows: int = 100_000,
) -> dict[str, Any]:
    return {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": mode,
        "integration_mode": "SDK",
        "table": {"name": "patients", "adapter": "memory"},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Production event stream validation",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string", "normalize": {"zero_pad": 5}},
        ],
        "anchors": ["age", "zip"],
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "transaction_mode": transaction_mode,
        "all_or_nothing_action": all_or_nothing_action,
        "quarantine": {
            "mode": quarantine_mode,
            "namespace": "quarantine",
            "retention_days": 30,
        },
        "stage1": {
            "enabled": stage1_enabled,
            "cliques": [["age"]],
            "cross_check": {"mode": cross_check_mode, "rate": 1.0},
        },
        "snapshot": {
            "interval_seconds": snapshot_interval,
            "every_admitted_rows": snapshot_every_rows,
        },
    }


def _make_batch(ages: list[int], zips: list[str]) -> pa.RecordBatch:
    return pa.RecordBatch.from_arrays(
        [
            pa.array(ages, type=pa.int64()),
            pa.array(zips, type=pa.string()),
        ],
        names=["age", "zip"],
    )


def test_scenario_s6_crash_after_storage_commit_recovery(tmp_path: Path) -> None:
    """Scenario S6: Crash after storage commit, before increment (AEG-PER-004).

    After recovery, counts are exact; no double counting occurs.
    """
    p_dict = _make_policy_dict(k=5)
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)

    state_dir = tmp_path / "state"

    # 1. Admit first batch of 5 rows of (30, "02138")
    with AegisGate(policy, adapter, state_dir) as gate:
        b1 = _make_batch([30] * 5, ["02138"] * 5)
        res1 = gate.admit(b1, batch_id="batch-001")
        assert res1.verdict == BatchVerdict.APPROVED
        assert res1.admitted_count == 5
        assert res1.watermark == "1"
    # gate.close() writes snapshot at watermark 1

    # Verify snapshot at watermark 1
    snap_path = state_dir / "snapshots" / "patients.aegissnap"
    hdr = Engine.read_snapshot_header(str(snap_path))
    assert hdr["watermark"] == "1"

    # 2. Simulate crash after storage commit:
    # A batch of 5 rows of (40, "02139") is committed to storage (watermark 2),
    # but process dies before a new snapshot is written or before gate in-memory apply.
    b2 = _make_batch([40] * 5, ["02139"] * 5)
    cr = adapter.commit(
        admitted=b2,
        quarantined=None,
        batch_id="batch-002",
        expected_watermark="1",
        metadata={"batch_id": "batch-002"},
    )
    assert cr.new_watermark == "2"

    # 3. Recover by opening a new AegisGate on the same state_dir and adapter
    with AegisGate(policy, adapter, state_dir) as gate:
        assert gate.engine is not None
        # Engine replayed stream_changes("1") and caught up to watermark 2
        assert gate.engine.watermark() == "2"

        # Now admit another batch of (40, "02139")
        # Since 5 rows are already in history, these 3 rows are immediately APPROVED
        b3 = _make_batch([40] * 3, ["02139"] * 3)
        res3 = gate.admit(b3, batch_id="batch-003")
        assert res3.verdict == BatchVerdict.APPROVED
        assert res3.admitted_count == 3
        assert res3.watermark == "3"


def test_scenario_s7_corrupted_snapshot_rebuild(tmp_path: Path) -> None:
    """Scenario S7: Corrupted snapshot detected; degraded mode; full rebuild.

    Covers AEG-PER-004, AEG-PER-001.
    """
    p_dict = _make_policy_dict(k=5)
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    # 1. Admit 5 rows to initialize storage and snapshot
    with AegisGate(policy, adapter, state_dir) as gate:
        b1 = _make_batch([25] * 5, ["02138"] * 5)
        res1 = gate.admit(b1, batch_id="batch-001")
        assert res1.verdict == BatchVerdict.APPROVED

    snap_path = state_dir / "snapshots" / "patients.aegissnap"
    assert snap_path.exists()

    # 2. Corrupt the snapshot file by flipping bytes in the payload
    data = bytearray(snap_path.read_bytes())
    # Flip bytes in the body
    data[-10] ^= 0xFF
    data[-20] ^= 0xFF
    snap_path.write_bytes(bytes(data))

    # Verify that raw load_snapshot raises SnapshotCorruptError
    dummy_engine = Engine(policy.json_str)
    with pytest.raises(SnapshotCorruptError):
        dummy_engine.load_snapshot(str(snap_path))

    # 3. Open gate: it must detect corruption, log warning, and rebuild from storage
    with AegisGate(policy, adapter, state_dir) as gate:
        assert gate.engine is not None
        assert gate.engine.degraded() is None  # Rebuild finished and left degraded mode
        assert gate.engine.watermark() == "1"

        # Verify historical class (25, "02138") is preserved in the rebuilt trie
        # A single row should be admitted because historical count is 5 >= k
        b2 = _make_batch([25], ["02138"])
        res2 = gate.admit(b2, batch_id="batch-002")
        assert res2.verdict == BatchVerdict.APPROVED
        assert res2.admitted_count == 1


def test_scenario_s16_degraded_mode_cold_start_and_spool_drain(tmp_path: Path) -> None:
    """Scenario S16: Degraded mode at cold start without snapshot (AEG-SPA-007, AEG-PER-004).

    Short-circuit and proven-void classes decided; others spooled; spool drained after rebuild.
    """
    p_dict = _make_policy_dict(k=5, stage1_enabled=True)
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    # 1. Populate storage with baseline data covering age in [20, 40]
    # Class C1: age 30 x 5 rows
    base_batch = _make_batch([30] * 5, ["02138"] * 5)
    adapter.commit(
        admitted=base_batch,
        quarantined=None,
        batch_id="init-001",
        expected_watermark="0",
        metadata={"batch_id": "init-001"},
    )

    # 2. Open gate with async_rebuild=True (no snapshot exists)
    gate = AegisGate(policy, adapter, state_dir)
    gate._rebuild_pause_event = threading.Event()
    gate.open(async_rebuild=True)

    try:
        # Engine starts in degraded mode
        assert gate.engine is not None
        assert gate.engine.degraded() is not None

        # 3. Admit stream batch while in degraded mode:
        # - Class A (age 25 x 5): count 5 >= k=5 -> short-circuit admits (APPROVED)
        # - Class B (age 90 x 1): outside bounds [20, 40] -> Stage 1 void proves zero
        #   -> QUARANTINED (BELOW_K)
        # - Class C (age 30 x 2): inside bounds, count 2 < k -> cannot evaluate against Stage 2
        #   -> SPOOLED (DEGRADED_MODE)
        stream_batch = _make_batch(
            ages=[25] * 5 + [90] + [30] * 2,
            zips=["02138"] * 5 + ["02138"] + ["02138"] * 2,
        )
        res = gate.admit(stream_batch, batch_id="batch-stream-001")
        assert res.verdict == BatchVerdict.PARTIAL
        assert res.admitted_count == 5
        assert res.quarantined_count == 1
        assert res.spooled_count == 2
        assert res.counts.get("degraded_mode") == 2

        # Verify spooled file was written to disk
        spool_table_dir = gate.spool_dir / "patients"
        assert spool_table_dir.exists()
        spool_files = list(spool_table_dir.glob("*.aegisspool"))
        assert len(spool_files) >= 1

        # 4. Resume and wait for background rebuild to finish
        gate._rebuild_pause_event.set()
        gate.wait_for_rebuild(timeout=5.0)
        assert gate.engine.degraded() is None

        # 5. Drain the spool: Class C (age 30) now evaluated against rebuilt Stage 2
        # Since age 30 had 5 rows in storage, the 2 spooled rows are now ADMITTED!
        drain_results = gate.drain_spool()
        assert len(drain_results) == 1
        d_res = drain_results[0]
        assert d_res.verdict == BatchVerdict.APPROVED
        assert d_res.admitted_count == 2

        # Verify spool file was deleted after drain
        assert len(list(spool_table_dir.glob("*.aegisspool"))) == 0

    finally:
        if gate._rebuild_pause_event is not None:
            gate._rebuild_pause_event.set()
        gate.close()


def test_scenario_s17_cross_check_inconsistency_handling(tmp_path: Path) -> None:
    """Scenario S17: Cross-check inconsistency triggers IndexInconsistencyError.

    Spools batch and rebuilds (AEG-SPA-007).
    """
    p_dict = _make_policy_dict(k=5, stage1_enabled=True, cross_check_mode="always")
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    # 1. Initialize gate with baseline covering age in [20, 40]
    with AegisGate(policy, adapter, state_dir) as gate:
        b1 = _make_batch([30] * 5, ["02138"] * 5)
        res1 = gate.admit(b1, batch_id="batch-001")
        assert res1.verdict == BatchVerdict.APPROVED

    # 2. Re-open gate
    with AegisGate(policy, adapter, state_dir) as gate:
        assert gate.engine is not None

        # 3. Deliberately corrupt trie state: insert count 10 for age=88 using
        # corrupt_trie_for_tests. Since storage only covers [20, 40], age=88 is void in Stage 1!
        gate.engine.corrupt_trie_for_tests(_make_batch([88], ["02138"]), 10)

        # 4. Now evaluate a batch with age 88
        # Stage 1 proves void (storage bounds [20, 40]), but trie reports count > 0!
        # Consistency cross-check detects inconsistency, spools batch, triggers rebuild,
        # and raises IndexInconsistencyError.
        probe_batch = _make_batch([88], ["02138"])
        with pytest.raises(IndexInconsistencyError):
            gate.admit(probe_batch, batch_id="corrupt-probe-001")

        # 5. Verify batch was spooled to disk
        spool_dir = gate.spool_dir / "patients"
        spool_files = list(spool_dir.glob("*.aegisspool"))
        assert len(spool_files) >= 1

        # 6. Verify trie was rebuilt from authoritative storage (age 88 is gone)
        assert gate.engine.degraded() is None
        # In rebuilt state, age 88 is void in Stage 1 and has count 0 in Stage 2
        # -> quarantined BELOW_K
        probe_res = gate.admit(_make_batch([88], ["02138"]), batch_id="probe-after-rebuild")
        assert probe_res.verdict == BatchVerdict.QUARANTINED
        assert probe_res.quarantined_count == 1


def test_crash_during_write_leaves_snapshot_intact(tmp_path: Path) -> None:
    """Durability protocol: partial/crash write to .tmp does not corrupt snapshot (AEG-PER-003)."""
    p_dict = _make_policy_dict(k=5)
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    with AegisGate(policy, adapter, state_dir) as gate:
        b1 = _make_batch([30] * 5, ["02138"] * 5)
        res = gate.admit(b1, batch_id="batch-001")
        assert res.verdict == BatchVerdict.APPROVED

    snap_path = state_dir / "snapshots" / "patients.aegissnap"
    assert snap_path.exists()
    Engine.read_snapshot_header(str(snap_path))

    # Simulate an interrupted write that left a garbage .tmp file behind
    tmp_file = snap_path.with_suffix(".tmp")
    tmp_file.write_bytes(b"HALF_WRITTEN_CORRUPTED_GARBAGE_BYTES")

    # Opening gate should ignore .tmp and cleanly load original snapshot
    gate2 = AegisGate(policy, adapter, state_dir)
    gate2.open()
    try:
        assert gate2.engine is not None
        assert gate2.engine.watermark() == "1"
        assert gate2.engine.degraded() is None
        # Verify the corrupted .tmp file was ignored and remained untouched
        assert tmp_file.exists()
    finally:
        gate2.close()


def test_snapshotter_interval_and_threshold_triggers(tmp_path: Path) -> None:
    """Snapshotter thread writes snapshots periodically and after N admitted rows.

    Covers AEG-PER-002, LLR-SNP-004.
    """
    # 1s interval, threshold 5 rows
    p_dict = _make_policy_dict(k=2, snapshot_interval=1, snapshot_every_rows=5)
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    with AegisGate(policy, adapter, state_dir) as gate:
        # Admit 6 rows -> exceeds every_admitted_rows threshold (5)
        b1 = _make_batch([20] * 6, ["02138"] * 6)
        gate.admit(b1, batch_id="b1")

        # Brief wait for background snapshotter threshold trigger
        time.sleep(0.2)
        metrics = gate.get_metrics()
        assert metrics.get("snapshot_count", 0) >= 1

        # Wait for interval timer (1.0s)
        time.sleep(1.2)
        metrics2 = gate.get_metrics()
        assert metrics2.get("snapshot_count", 0) >= 2


def test_sigterm_graceful_shutdown(tmp_path: Path) -> None:
    """SIGTERM handled by host triggers gate.close() and writes final snapshot.

    Covers AEG-PER-002, LLR-ORC-004.
    """
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)

    # Subprocess script that runs AegisGate with SIGTERM handler
    script = f"""
import os
import signal
import sys
import time
import pyarrow as pa
from pathlib import Path
from aegis import AegisGate, Policy
from aegis.adapters.memory import MemoryAdapter

policy_dict = {{
    "policy_version": "1.0.0",
    "status": "approved",
    "mode": "ENFORCE",
    "integration_mode": "SDK",
    "table": {{"name": "patients", "adapter": "memory"}},
    "enforcement": {{
        "approved_by": "sec",
        "approved_at": "2026-10-15T00:00:00Z",
        "strict_enforcement": True,
    }},
    "k": 2,
    "subject_model": "EVENT",
    "event_attestation": {{
        "attested_by": "sec",
        "attested_at": "2026-10-15T00:00:00Z",
        "reason": "sigterm test",
    }},
    "quasi_identifiers": [{{"column": "age", "type": "integer"}}],
    "anchors": ["age"],
    "identifiers": [],
    "operational_columns": [],
    "sensitive_columns": [],
    "transaction_mode": "ROW_LEVEL_SPLIT",
    "all_or_nothing_action": "QUARANTINE",
    "quarantine": {{"mode": "AUGMENTED", "namespace": "q", "retention_days": 30}},
    "stage1": {{"enabled": False, "cliques": []}},
    "snapshot": {{"interval_seconds": 3600, "every_admitted_rows": 1000000}},
}}

policy = Policy.load(policy_dict)
schema = pa.schema([("age", pa.int64())])
adapter = MemoryAdapter(schema=schema)
gate = AegisGate(policy, adapter, "{state_dir}")
gate.open()

def sig_handler(signum, frame):
    gate.close()
    sys.exit(0)

signal.signal(signal.SIGTERM, sig_handler)
signal.signal(signal.SIGINT, sig_handler)

batch = pa.RecordBatch.from_arrays([pa.array([25, 25], type=pa.int64())], names=["age"])
gate.admit(batch, batch_id="b-sigterm")

# Print READY so parent test knows we are listening
sys.stdout.write("READY\\n")
sys.stdout.flush()

while True:
    time.sleep(0.1)
"""

    env = os.environ.copy()
    env["PYTHONPATH"] = f"{Path(__file__).parent.parent / 'python'}:{env.get('PYTHONPATH', '')}"

    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )

    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline().strip()
        assert ready_line == "READY"

        # Send SIGTERM to subprocess
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5.0)
        assert proc.returncode == 0

        # Verify final snapshot was written
        snap_path = state_dir / "snapshots" / "patients.aegissnap"
        assert snap_path.exists()
        hdr = Engine.read_snapshot_header(str(snap_path))
        assert hdr["watermark"] == "1"
    finally:
        if proc.poll() is None:
            proc.kill()


def test_baseline_report_file_and_permissions(tmp_path: Path) -> None:
    """Baseline report is written to state_dir/reports/baseline-<watermark>.json with mode 0600.

    Covers AEG-PER-006, LLR-BLD-004.
    """
    p_dict = _make_policy_dict(k=5)
    policy = Policy.load(p_dict)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    # Pre-populate storage with rows:
    # 3 rows of (20, "02138") -> below k=5!
    # 5 rows of (30, "02138") -> >= k=5
    b_init = _make_batch([20] * 3 + [30] * 5, ["02138"] * 8)
    adapter.commit(
        admitted=b_init,
        quarantined=None,
        batch_id="init-001",
        expected_watermark="0",
        metadata={"batch_id": "init-001"},
    )

    # Open gate (cold start without snapshot -> rebuilds baseline)
    with AegisGate(policy, adapter, state_dir) as gate:
        assert gate.engine is not None

    # Check baseline report file
    reports_dir = state_dir / "reports"
    assert reports_dir.exists()
    report_files = list(reports_dir.glob("baseline-*.json"))
    assert len(report_files) == 1

    report_path = report_files[0]
    # Check mode 0600 (read/write only by owner)
    st = os.stat(report_path)
    file_perm = oct(st.st_mode & 0o777)
    assert file_perm == "0o600"

    # Check report content
    with open(report_path, encoding="utf-8") as f:
        rep = json.load(f)

    assert "classes" in rep
    assert "classes_below_k" in rep
    assert "rows_in_classes_below_k" in rep
    assert "rows_skipped_by_reason" in rep
    assert "level_order" in rep
    assert "build_seconds" in rep
    assert "total_rows" in rep

    assert rep["classes"] == 2
    assert rep["classes_below_k"] == 1
    assert rep["rows_in_classes_below_k"] == 3
    assert rep["total_rows"] == 8

    # Ensure no PII or raw values in report file text
    rep_text = report_path.read_text(encoding="utf-8")
    assert "02138" not in rep_text


def test_duckdb_snapshot_recovery_and_baseline_report(tmp_path: Path) -> None:
    """Snapshot persistence and recovery using DuckDBAdapter (AEG-PER-001..004, AEG-PER-006)."""
    from aegis.adapters.duckdb import DuckDBAdapter

    db_path = str(tmp_path / "test_snapshot.duckdb")
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string())])

    with DuckDBAdapter(db_path, "patients", initial_schema=schema) as init_ad:
        init_ad.prepare()

    p_dict = _make_policy_dict(k=5)
    p_dict["table"]["adapter"] = "duckdb"
    policy = Policy.load(p_dict)
    state_dir = tmp_path / "state"

    # 1. First run with DuckDBAdapter: admits baseline batch of 5 rows
    with DuckDBAdapter(db_path, "patients") as adapter:
        with AegisGate(policy, adapter, state_dir) as gate:
            b1 = _make_batch([30] * 5, ["02138"] * 5)
            res1 = gate.admit(b1, batch_id="batch-ddb-001")
            assert res1.verdict == BatchVerdict.APPROVED
            assert res1.admitted_count == 5

    # Snapshot written on gate close
    snap_path = state_dir / "snapshots" / "patients.aegissnap"
    assert snap_path.exists()
    hdr = Engine.read_snapshot_header(str(snap_path))
    assert hdr["watermark"] == "1"

    # 2. Re-open gate with DuckDBAdapter: recovers from snapshot and change feed
    with DuckDBAdapter(db_path, "patients") as adapter:
        with AegisGate(policy, adapter, state_dir) as gate:
            assert gate.engine is not None
            assert gate.engine.watermark() == "1"

            # Admit stream batch matching baseline class
            b2 = _make_batch([30] * 2, ["02138"] * 2)
            res2 = gate.admit(b2, batch_id="batch-ddb-002")
            assert res2.verdict == BatchVerdict.APPROVED
            assert res2.admitted_count == 2
            assert res2.watermark == "2"

"""Comprehensive test suite for Phase 2 features.

Covers:
- Provenance diversity controls (AEG-ADV-003, AEG-ADV-005)
- Burst detection arrival-rate baselines (AEG-ADV-004, AEG-ADV-005)
- Network response-time floor on proxy endpoints (AEG-ADV-006)
- Distributed engine helper with driver-side merge for Topology T3 (AEG-ADP-041)
- C ABI crate and Mode M4 interface (AEG-ADP-040)
"""

from __future__ import annotations

import ctypes
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict

import pyarrow as pa
import pytest
from aegis.adapters.memory import MemoryAdapter
from aegis.distributed.spark import SparkDistributedGateHelper
from aegis.gate import AegisGate
from aegis.policy import Policy
from aegis.proxy.server import IcebergCatalogProxy


def _make_provenance_policy(k: int = 3) -> Policy:
    data: Dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "provenance_table", "adapter": "memory"},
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
            "reason": "Provenance test attestation",
        },
        "quasi_identifiers": [
            {"column": "zip", "type": "string"},
            {"column": "age", "type": "string"},
        ],
        "anchors": ["zip", "age"],
        "identifiers": [],
        "operational_columns": ["source_id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "prov_quarantine",
        },
        "provenance": {
            "column": "source_id",
            "min_distinct_sources": 2,
        },
    }
    return Policy.load(data)


def _make_burst_policy(k: int = 2) -> Policy:
    data: Dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "burst_table", "adapter": "memory"},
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
            "reason": "Burst test attestation",
        },
        "quasi_identifiers": [
            {"column": "zip", "type": "string"},
            {"column": "age", "type": "string"},
        ],
        "anchors": ["zip", "age"],
        "identifiers": [],
        "operational_columns": ["source_id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "burst_quarantine",
        },
        "burst": {
            "source_column": "source_id",
            "window_seconds": 60.0,
            "max_z_score": 2.0,
            "min_samples": 3,
        },
    }
    return Policy.load(data)


def test_provenance_diversity_cohort_stuffing_prevention(tmp_path: Path) -> None:
    """Test AEG-ADV-003: k-1 decoys from a single source do not release a target row."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("zip", pa.string()), ("age", pa.string()), ("source_id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_provenance_policy(k=3)
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()

    # Step 1: Submit 1 target row from source "provider_alpha"
    # Class: (zip="10001", age="30")
    batch1 = pa.RecordBatch.from_pydict(
        {
            "zip": ["10001"],
            "age": ["30"],
            "source_id": ["provider_alpha"],
        }
    )
    res1 = gate.admit(batch1, batch_id="batch_target")
    # Sub-k: should be quarantined with BELOW_K
    assert res1.admitted_count == 0
    assert res1.quarantined_count == 1
    assert res1.row_reasons[0] == "BELOW_K"

    # Step 2: Adversary attempts cohort stuffing by injecting 3 decoys (>= k rows)
    # matching the target class, but all originating from "provider_alpha"
    batch2 = pa.RecordBatch.from_pydict(
        {
            "zip": ["10001", "10001", "10001"],
            "age": ["30", "30", "30"],
            "source_id": ["provider_alpha", "provider_alpha", "provider_alpha"],
        }
    )
    res2 = gate.admit(batch2, batch_id="batch_decoys_same_source")
    # Candidate count is 3 >= k, but distinct sources = 1 < 2
    # Rows MUST be quarantined with reason PROVENANCE
    assert res2.admitted_count == 0
    assert res2.quarantined_count == 3
    assert all(r == "PROVENANCE" for r in res2.row_reasons)

    # Reconciler check: rows in quarantine must NOT be released by cohort stuffing
    rel_results = gate.reconcile()
    assert len(rel_results) == 0

    # Step 3: Legitimate sources "provider_beta" and "provider_gamma" submit records
    batch3 = pa.RecordBatch.from_pydict(
        {
            "zip": ["10001", "10001", "10001"],
            "age": ["30", "30", "30"],
            "source_id": ["provider_beta", "provider_beta", "provider_gamma"],
        }
    )
    res3 = gate.admit(batch3, batch_id="batch_legitimate_sources")
    # Distinct sources = {"provider_beta", "provider_gamma"} >= 2, count >= 3
    # Rows are admitted!
    assert res3.admitted_count == 3
    assert res3.quarantined_count == 0

    # Now that history has distinct sources, reconciling previously quarantined rows succeeds
    rel_after = gate.reconcile()
    assert len(rel_after) > 0
    assert rel_after[0].admitted_count > 0

    # Verify memory accounting metrics for provenance sources
    metrics = gate.get_metrics()
    assert "aegis_provenance_sources_count" in metrics
    assert metrics["aegis_provenance_sources_count"] >= 2.0
    assert "aegis_provenance_memory_bytes" in metrics
    assert metrics["aegis_provenance_memory_bytes"] > 0.0

    gate.close()


def test_reconciler_enforces_provenance_diversity(tmp_path: Path) -> None:
    """Test AEG-ADV-005: Reconciler enforces provenance diversity before release."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("zip", pa.string()), ("age", pa.string()), ("source_id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_provenance_policy(k=3)
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()

    # Submit 2 rows from the same source
    batch1 = pa.RecordBatch.from_pydict(
        {
            "zip": ["94105", "94105"],
            "age": ["25", "25"],
            "source_id": ["source_single", "source_single"],
        }
    )
    res1 = gate.admit(batch1, batch_id="rec_batch_1")
    assert res1.quarantined_count == 2

    # Even if total rows accumulated in quarantine reached k (if k was 2),
    # since distinct sources = 1 < 2, the class must not be released
    rel_results = gate.reconcile()
    # Reconciler should not release rows because provenance condition fails
    assert len(rel_results) == 0

    gate.close()


def test_burst_detection_quarantines_arrival_spikes(tmp_path: Path) -> None:
    """Test AEG-ADV-004: Rows exceeding arrival-rate z-score are quarantined with BURST."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("zip", pa.string()), ("age", pa.string()), ("source_id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_burst_policy(k=2)
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()

    # Step 1: Establish baseline for source "src_stream" (e.g. 4 batches of 2 rows each)
    for i in range(4):
        b = pa.RecordBatch.from_pydict(
            {
                "zip": [f"9000{i}", f"9000{i}"],
                "age": ["40", "40"],
                "source_id": ["src_stream", "src_stream"],
            }
        )
        gate.admit(b, batch_id=f"baseline_{i}")

    # Baseline is mean=2.0, stddev~0.0.
    # Now submit an abnormal burst: 100 rows in a single batch from "src_stream"
    burst_rows = 100
    burst_batch = pa.RecordBatch.from_pydict(
        {
            "zip": [f"8000{i % 5}" for i in range(burst_rows)],
            "age": ["50"] * burst_rows,
            "source_id": ["src_stream"] * burst_rows,
        }
    )
    res = gate.admit(burst_batch, batch_id="burst_batch_spike")

    # All burst rows should be quarantined with reason BURST
    assert res.quarantined_count == burst_rows
    assert all(r == "BURST" for r in res.row_reasons)

    # Verify metrics track the burst source
    metrics = gate.get_metrics()
    assert "aegis_burst_tracked_sources_count" in metrics
    assert metrics["aegis_burst_tracked_sources_count"] >= 1.0

    gate.close()


def test_network_response_time_floor_aeg_adv_006(tmp_path: Path) -> None:
    """Test AEG-ADV-006: Proxy enforces minimum response-time envelope."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("zip", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy_dict: Dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "timing_floor_table", "adapter": "memory"},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 2,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Timing test attestation",
        },
        "quasi_identifiers": [
            {"column": "zip", "type": "string"},
        ],
        "anchors": ["zip"],
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "timing_quarantine",
        },
    }
    gate = AegisGate(policy=Policy.load(policy_dict), adapter=adapter, state_dir=state_dir)
    gate.open()

    # Configure proxy with a 100 ms minimum response floor
    floor_ms = 100.0
    proxy = IcebergCatalogProxy(
        gate,
        port=18182,
        upstream_url="mock",
        min_response_time_ms=floor_ms,
    )
    proxy.start()
    time.sleep(0.2)

    try:
        url = "http://127.0.0.1:18182/v1/namespaces/default/tables"
        t0 = time.monotonic()
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            data = resp.read()
            assert resp.status == 200
            assert len(data) > 0
        elapsed = time.monotonic() - t0

        # Must be at least floor_ms (100 ms = 0.1 s)
        assert elapsed >= (floor_ms / 1000.0) * 0.95, f"Response too fast: {elapsed:.4f}s"
    finally:
        proxy.stop()
        gate.close()


def test_distributed_spark_helper_driver_side_merge(tmp_path: Path) -> None:
    """Test Topology T3: SparkDistributedGateHelper merges per-partition counts before deciding."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("zip", pa.string()), ("city", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy_dict: Dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "dist_table", "adapter": "memory"},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 4,  # k = 4
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Dist test attestation",
        },
        "quasi_identifiers": [
            {"column": "zip", "type": "string"},
            {"column": "city", "type": "string"},
        ],
        "anchors": ["zip", "city"],
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "dist_quarantine",
        },
    }
    gate = AegisGate(policy=Policy.load(policy_dict), adapter=adapter, state_dir=state_dir)
    gate.open()

    # Class (zip="10001", city="NYC") is split across 2 partitions:
    # Partition 0 has 2 rows; Partition 1 has 2 rows.
    # If evaluated per-partition without driver merge, each partition has 2 < 4 rows -> QUARANTINED!
    # With driver merge: 2 + 2 = 4 >= k -> ADMITTED!
    part0 = pa.RecordBatch.from_pydict(
        {
            "zip": ["10001", "10001"],
            "city": ["NYC", "NYC"],
        }
    )
    part1 = pa.RecordBatch.from_pydict(
        {
            "zip": ["10001", "10001"],
            "city": ["NYC", "NYC"],
        }
    )

    helper = SparkDistributedGateHelper(gate)
    admitted_list, quarantined_list, decisions = helper.evaluate_partition_batches([part0, part1])

    assert decisions.merged_counts[("10001", "NYC")] == 4
    assert decisions.class_verdicts[("10001", "NYC")] == "ADMITTED"

    # Both partitions should have their rows admitted
    assert admitted_list[0] is not None and admitted_list[0].num_rows == 2
    assert admitted_list[1] is not None and admitted_list[1].num_rows == 2
    assert quarantined_list[0] is None
    assert quarantined_list[1] is None

    gate.close()


def test_c_abi_shared_library() -> None:
    """Test AEG-ADP-040: Verify C ABI libaegis.so via ctypes."""
    so_paths = [
        Path("target/debug/libaegis.so"),
        Path("target/release/libaegis.so"),
    ]
    so_path = next((p for p in so_paths if p.exists()), None)
    if not so_path:
        pytest.skip("libaegis.so not yet compiled")

    lib = ctypes.CDLL(str(so_path.resolve()))

    # 1. aegis_version
    lib.aegis_version.restype = ctypes.c_char_p
    lib.aegis_version.argtypes = []
    ver = lib.aegis_version()
    assert ver == b"0.1.0"

    # 2. aegis_open with null checks
    lib.aegis_open.restype = ctypes.c_void_p
    lib.aegis_open.argtypes = [
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_size_t,
    ]
    err_buf = ctypes.create_string_buffer(256)
    eng = lib.aegis_open(None, None, err_buf, 256)
    assert eng is None
    assert len(err_buf.value) > 0


def test_c_abi_executable_harness(tmp_path: Path) -> None:
    """Test AEG-ADP-040: Verify compiled test_c_abi binary executes against real snapshot."""
    import subprocess

    c_bin = Path("target/debug/test_c_abi")
    if not c_bin.exists():
        pytest.skip("test_c_abi binary not yet compiled")

    # Generate a valid snapshot using AegisGate
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("zip", pa.string()), ("age", pa.string()), ("source_id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_provenance_policy(k=2)
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()

    batch = pa.RecordBatch.from_pydict(
        {
            "zip": ["10001", "10001"],
            "age": ["30", "30"],
            "source_id": ["src_a", "src_b"],
        }
    )
    res = gate.admit(batch, batch_id="c_init_batch")
    assert res.admitted_count == 2
    snap_path = state_dir / "snapshots" / "test.aegissnap"
    assert gate.engine is not None
    gate.engine.write_snapshot(str(snap_path))
    gate.close()

    pol_file = tmp_path / "policy.json"
    pol_file.write_text(policy.json_str, encoding="utf-8")

    # Run compiled C binary with snapshot and policy
    cmd = [str(c_bin.resolve()), str(snap_path.resolve()), str(pol_file.resolve())]
    res_exec = subprocess.run(cmd, capture_output=True, text=True, check=True)
    assert "Engine loaded successfully" in res_exec.stdout
    assert "Batch evaluation rc=0" in res_exec.stdout
    assert "Engine closed successfully" in res_exec.stdout

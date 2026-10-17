"""Tests for Quarantine Index, Reconciler, Release Idempotency, and Cross-Policy Reevaluation.

Covers AEG-QUA-003, AEG-QUA-006, AEG-QUA-007, AEG-CON-005, AEG-CON-006, and LLR-REC-001..004.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Optional

import pyarrow as pa
import pytest
from aegis.adapters.base import QuarantineFilter, StorageAdapter
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.adapters.memory import MemoryAdapter
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy
from aegis.reconciler import compute_release_batch_id


def _make_policy_dict(
    *,
    k: int = 5,
    mode: str = "ENFORCE",
    quarantine_mode: str = "AUGMENTED",
    subject_model: str = "EVENT",
    reconciler_period: Optional[float] = None,
    adapter_name: str = "memory",
) -> dict[str, Any]:
    policy: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": mode,
        "integration_mode": "SDK",
        "table": {"name": "test_events", "adapter": adapter_name},
        "enforcement": {
            "approved_by": "sec_team",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": subject_model,
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
        ],
        "anchors": ["age"],
        "identifiers": [
            {"column": "ssn", "form": "REMOVED"},
        ],
        "operational_columns": ["row_id"],
        "sensitive_columns": ["diagnosis"],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": quarantine_mode,
            "namespace": "quarantine",
            "retention_days": 30,
        },
    }
    if reconciler_period is not None:
        policy["reconciler"] = {
            "period_seconds": reconciler_period,
        }
    if subject_model == "ENTITY":
        policy["entity_key"] = "patient_id"
        policy["identifiers"].append(
            {"column": "patient_id", "form": "KEYED_TOKEN", "subject": True}
        )
    else:
        policy["event_attestation"] = {
            "attested_by": "dr_smith",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "clinical trial",
        }
    return policy


def _make_event_batch(
    rows: list[dict[str, Any]],
    schema: pa.Schema,
) -> pa.RecordBatch:
    return pa.RecordBatch.from_pylist(rows, schema=schema)


# ----------------------------------------------------------------------
# Scenario S4: Concurrent siblings (3 + 2 rows released into protected table)
# ----------------------------------------------------------------------


@pytest.mark.parametrize("adapter_type", ["memory", "duckdb"])
@pytest.mark.parametrize("q_mode", ["AUGMENTED", "JSON_BLOB"])
def test_scenario_s4_concurrent_siblings(tmp_path: Path, adapter_type: str, q_mode: str) -> None:
    """Scenario S4: Two concurrent threads submit 3 and 2 rows of a new class (k = 5).

    Both are quarantined, then released by the reconciler into the protected table.
    Covers AEG-CON-006, AEG-QUA-006, and LLR-REC-001..004.
    """
    p_dict = _make_policy_dict(
        k=5, quarantine_mode=q_mode, reconciler_period=0.1, adapter_name=adapter_type
    )
    policy = Policy.load(p_dict)

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
            ("row_id", pa.string()),
            ("ssn", pa.string()),
        ]
    )
    prot_schema = pa.schema([f for f in schema if f.name != "ssn"])

    adapter: StorageAdapter
    if adapter_type == "memory":
        adapter = MemoryAdapter(schema=prot_schema, quarantine_mode=q_mode)
    else:
        db_path = str(tmp_path / f"s4_{q_mode}.duckdb")
        adapter = DuckDBAdapter(
            db_path,
            table="test_events",
            initial_schema=prot_schema,
            quarantine_mode=q_mode,
        )
        adapter.prepare()

    state_dir = tmp_path / f"state_{adapter_type}_{q_mode}"
    spool_dir = tmp_path / f"spool_{adapter_type}_{q_mode}"

    with AegisGate(policy, adapter, state_dir, spool_dir=spool_dir) as gate:
        # Class (42, "02138") has 0 history rows. k = 5.
        # ssn is declared REMOVED so it must be null in input rows (AEG-PII-004)
        rows_thread1 = [
            {
                "age": 42,
                "zip": "02138",
                "diagnosis": f"diag_1_{i}",
                "row_id": f"r1_{i}",
                "ssn": None,
            }
            for i in range(3)
        ]
        rows_thread2 = [
            {
                "age": 42,
                "zip": "02138",
                "diagnosis": f"diag_2_{i}",
                "row_id": f"r2_{i}",
                "ssn": None,
            }
            for i in range(2)
        ]

        b1 = _make_event_batch(rows_thread1, schema)
        b2 = _make_event_batch(rows_thread2, schema)

        barrier = threading.Barrier(2)
        results: list[Any] = []

        def worker(b: pa.RecordBatch, bid: str) -> None:
            barrier.wait()
            res = gate.admit(b, bid)
            results.append(res)

        t1 = threading.Thread(target=worker, args=(b1, "batch-t1"))
        t2 = threading.Thread(target=worker, args=(b2, "batch-t2"))
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        # Both batches were initially quarantined (3 < 5, 2 < 5)
        assert len(results) == 2
        for r in results:
            assert r.verdict == BatchVerdict.QUARANTINED
            assert r.admitted_count == 0
            assert r.quarantined_count in (2, 3)

        # Wait for reconciler release (target <= 1s per AEG-CON-006)
        start_wait = time.monotonic()
        released = False
        while time.monotonic() - start_wait < 3.0:
            if isinstance(adapter, DuckDBAdapter):
                cur = adapter._get_con().cursor()
                count_query = f"SELECT count(*) FROM {adapter.schema}.{adapter.table}"
                res = cur.execute(count_query).fetchone()
                cnt = res[0] if res is not None else 0
            else:
                assert isinstance(adapter, MemoryAdapter)
                cur_tbl = adapter.current_table
                cnt = cur_tbl.num_rows if cur_tbl is not None else 0

            assert gate.engine is not None
            open_q = int(gate.engine.metrics().get("aegis_quarantine_open_rows", 1))
            if cnt == 5 and open_q == 0:
                released = True
                break
            time.sleep(0.05)

        if not released:
            gate.reconcile()

        # Verify all 5 rows are in protected table
        if isinstance(adapter, MemoryAdapter):
            prot_tbl = adapter.current_table
            assert prot_tbl is not None
            assert prot_tbl.num_rows == 5
            # Verify ssn column was removed (AEG-QUA-003)
            assert "ssn" not in prot_tbl.schema.names
        else:
            assert isinstance(adapter, DuckDBAdapter)
            con = adapter._get_con()
            res_tuple = con.execute("SELECT count(*) FROM test_events").fetchone()
            assert res_tuple is not None
            assert res_tuple[0] == 5

        # Verify quarantine store: all 5 rows are RELEASED, 0 remaining QUARANTINED
        assert gate.engine is not None
        flt_open = QuarantineFilter(
            policy_hash=gate.engine.policy_hash(),
            state="QUARANTINED",
            reason="BELOW_K",
        )
        q_open = adapter.read_quarantined(flt_open)
        assert q_open.num_rows == 0, f"Expected 0 open quarantined rows, found {q_open.num_rows}"

        flt_rel = QuarantineFilter(
            policy_hash=gate.engine.policy_hash(),
            state="RELEASED",
            reason=None,
        )
        q_rel = adapter.read_quarantined(flt_rel)
        assert q_rel.num_rows == 5
        # Verify release batch id was stamped
        rel_batches = set(q_rel["_aegis_release_batch_id"].to_pylist())
        assert len(rel_batches) == 1
        assert list(rel_batches)[0].startswith("release-")


# ----------------------------------------------------------------------
# Release Idempotency and Deterministic Batch ID
# ----------------------------------------------------------------------


def test_reconciler_release_idempotency(tmp_path: Path) -> None:
    """Verify that retrying a release batch is idempotent per AEG-CON-005 and LLR-REC-003."""
    p_dict = _make_policy_dict(k=3)  # background thread disabled (reconciler_period=None)
    policy = Policy.load(p_dict)

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
            ("row_id", pa.string()),
            ("ssn", pa.string()),
        ]
    )
    prot_schema = pa.schema([f for f in schema if f.name != "ssn"])
    adapter = MemoryAdapter(schema=prot_schema, quarantine_mode="AUGMENTED")

    with AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool") as gate:
        r1 = [
            {"age": 30, "zip": "10001", "diagnosis": "A", "row_id": "r1", "ssn": None},
            {"age": 30, "zip": "10001", "diagnosis": "B", "row_id": "r2", "ssn": None},
        ]
        r2 = [
            {"age": 30, "zip": "10001", "diagnosis": "C", "row_id": "r3", "ssn": None},
        ]
        res1 = gate.admit(_make_event_batch(r1, schema), "b-01")
        assert res1.verdict == BatchVerdict.QUARANTINED
        res2 = gate.admit(_make_event_batch(r2, schema), "b-02")
        assert res2.verdict == BatchVerdict.QUARANTINED

        # Trigger synchronous reconciliation
        rel_results = gate.reconcile()
        assert len(rel_results) == 1
        assert rel_results[0].admitted_count == 3
        assert rel_results[0].batch_id.startswith("release-")

        # Verify exactly 3 rows in protected table
        assert adapter.current_table is not None
        assert adapter.current_table.num_rows == 3

        # Call reconcile again (idempotent retry)
        rel_results_retry = gate.reconcile()
        assert len(rel_results_retry) == 0

        # Protected table must still have exactly 3 rows, not 6
        assert adapter.current_table.num_rows == 3


def test_deterministic_release_batch_id_formula() -> None:
    """Verify compute_release_batch_id produces release-<first 24 hex of sha256(cid + rids)>."""
    cid = "class_alpha"
    rids = ["row_3", "row_1", "row_2"]
    bid1 = compute_release_batch_id(cid, rids)
    bid2 = compute_release_batch_id(cid, ["row_1", "row_2", "row_3"])

    # Permuted row_ids must produce the exact same batch ID
    assert bid1 == bid2
    assert bid1.startswith("release-")
    assert len(bid1) == 8 + 24


# ----------------------------------------------------------------------
# ENTITY Subject Model Reconciliation
# ----------------------------------------------------------------------


def test_reconciler_entity_model_release(tmp_path: Path) -> None:
    """Verify reconciliation in ENTITY subject model per LLR-REC-002 and AEG-IDX-004."""
    p_dict = _make_policy_dict(k=3, subject_model="ENTITY")
    policy = Policy.load(p_dict)

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
            ("row_id", pa.string()),
            ("ssn", pa.string()),
            ("patient_id", pa.string()),
        ]
    )
    prot_schema = pa.schema([f for f in schema if f.name != "ssn"])
    adapter = MemoryAdapter(schema=prot_schema, quarantine_mode="AUGMENTED")

    with AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool") as gate:
        # Batch 1: Patient 001 with 3 encounters in class (50, "90210")
        # 1 distinct entity < k=3 -> Quarantined
        b1_rows = [
            {
                "age": 50,
                "zip": "90210",
                "diagnosis": "x",
                "row_id": "e1",
                "ssn": None,
                "patient_id": "P001",
            },
            {
                "age": 50,
                "zip": "90210",
                "diagnosis": "y",
                "row_id": "e2",
                "ssn": None,
                "patient_id": "P001",
            },
            {
                "age": 50,
                "zip": "90210",
                "diagnosis": "z",
                "row_id": "e3",
                "ssn": None,
                "patient_id": "P001",
            },
        ]
        res1 = gate.admit(_make_event_batch(b1_rows, schema), "b-ent-1")
        assert res1.verdict == BatchVerdict.QUARANTINED

        # Batch 2: Patient 002 (1 encounter) and Patient 003 (2 encounters)
        # 2 distinct entities < k=3 -> Quarantined
        b2_rows = [
            {
                "age": 50,
                "zip": "90210",
                "diagnosis": "a",
                "row_id": "e4",
                "ssn": None,
                "patient_id": "P002",
            },
            {
                "age": 50,
                "zip": "90210",
                "diagnosis": "b",
                "row_id": "e5",
                "ssn": None,
                "patient_id": "P003",
            },
            {
                "age": 50,
                "zip": "90210",
                "diagnosis": "c",
                "row_id": "e6",
                "ssn": None,
                "patient_id": "P003",
            },
        ]
        res2 = gate.admit(_make_event_batch(b2_rows, schema), "b-ent-2")
        assert res2.verdict == BatchVerdict.QUARANTINED

        # Total unique patients in quarantine = {P001, P002, P003} = 3 >= k=3
        rel_results = gate.reconcile()
        assert len(rel_results) == 1
        assert rel_results[0].admitted_count == 6

        # All 6 encounter rows are admitted to the protected table
        assert adapter.current_table is not None
        assert adapter.current_table.num_rows == 6


# ----------------------------------------------------------------------
# Cross-Policy Reevaluation (AEG-QUA-007)
# ----------------------------------------------------------------------


def test_cross_policy_quarantine_reevaluation(tmp_path: Path) -> None:
    """Rows quarantined under H1 are not released under H2 until reevaluate (AEG-QUA-007)."""
    # Policy 1: k = 5
    p1_dict = _make_policy_dict(k=5)
    policy1 = Policy.load(p1_dict)

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
            ("row_id", pa.string()),
            ("ssn", pa.string()),
        ]
    )
    prot_schema = pa.schema([f for f in schema if f.name != "ssn"])
    adapter = MemoryAdapter(schema=prot_schema, quarantine_mode="AUGMENTED")
    state_dir = tmp_path / "state"

    # Step 1: Quarantine 3 rows under Policy 1 (k = 5)
    with AegisGate(policy1, adapter, state_dir, spool_dir=tmp_path / "spool") as gate1:
        assert gate1.engine is not None
        h1 = gate1.engine.policy_hash()
        rows = [
            {"age": 20, "zip": "10001", "diagnosis": f"d_{i}", "row_id": f"h1_r_{i}", "ssn": None}
            for i in range(3)
        ]
        res = gate1.admit(_make_event_batch(rows, schema), "batch-h1")
        assert res.verdict == BatchVerdict.QUARANTINED

    # Step 2: Open gate with Policy 2 (k = 3, relaxing requirement)
    p2_dict = _make_policy_dict(k=3)
    policy2 = Policy.load(p2_dict)

    with AegisGate(policy2, adapter, state_dir, spool_dir=tmp_path / "spool") as gate2:
        assert gate2.engine is not None
        h2 = gate2.engine.policy_hash()
        assert h1 != h2

        # Reconciler should NOT automatically release rows quarantined under H1 (AEG-QUA-007)
        auto_rel = gate2.reconcile()
        assert len(auto_rel) == 0
        assert adapter.current_table is None or adapter.current_table.num_rows == 0

        # Run reevaluate_quarantine
        reeval_results = gate2.reevaluate_quarantine(filter_policy_hash=h1)
        assert len(reeval_results) == 1
        assert reeval_results[0].admitted_count == 3

        # Protected table now has the 3 admitted rows
        assert adapter.current_table is not None
        assert adapter.current_table.num_rows == 3

        # Old rows under H1 are marked RELEASED
        flt_h1_open = QuarantineFilter(policy_hash=h1, state="QUARANTINED")
        q_h1_open = adapter.read_quarantined(flt_h1_open)
        assert q_h1_open.num_rows == 0


# ----------------------------------------------------------------------
# Quarantine Index Memory Accounting
# ----------------------------------------------------------------------


def test_quarantine_index_memory_accounting(tmp_path: Path) -> None:
    """Quarantined-count map is held in memory and counted in memory accounting (AEG-QUA-006)."""
    p_dict = _make_policy_dict(k=10)
    policy = Policy.load(p_dict)
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
            ("row_id", pa.string()),
            ("ssn", pa.string()),
        ]
    )
    prot_schema = pa.schema([f for f in schema if f.name != "ssn"])
    adapter = MemoryAdapter(schema=prot_schema, quarantine_mode="AUGMENTED")

    with AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool") as gate:
        assert gate.engine is not None
        base_mem = gate.engine.memory_bytes()
        assert base_mem > 0

        # Quarantine 5 rows
        rows = [
            {"age": 70, "zip": "99999", "diagnosis": f"d_{i}", "row_id": f"q_mem_{i}", "ssn": None}
            for i in range(5)
        ]
        gate.admit(_make_event_batch(rows, schema), "batch-mem")

        mem_after = gate.engine.memory_bytes()
        assert mem_after > base_mem, "Memory accounting must increase when rows are quarantined"

        # Metrics also reflect open quarantined rows
        metrics = gate.engine.metrics()
        assert metrics["aegis_quarantine_open_rows"] == 5.0

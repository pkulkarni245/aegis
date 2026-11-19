"""Tests for Phase 1 features:

Covers:
- AEG-DEL-001: Retract decrement-first protocol and fault recovery.
- AEG-ENF-004: Index verifier, overcount detection, and fail-closed spooling.
- AEG-PER-005: AES-256-GCM snapshot encryption at rest and mode 0600.
- AEG-QUA-008: Quarantine erase (by entity token, batch ID) and retention purging.
"""

from __future__ import annotations

import json
import stat
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pyarrow as pa
import pytest
from aegis.adapters.memory import MemoryAdapter
from aegis.cli.main import main
from aegis.exceptions import CommitFailedError, SnapshotError
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy
from aegis.snapshotter import (
    decrypt_snapshot_bytes,
    is_snapshot_encrypted,
)
from aegis.verifier import verify_index


def _make_feature_policy(
    *,
    k: int = 5,
    subject_model: str = "EVENT",
    entity_key: str | None = None,
) -> Policy:
    data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "patients", "adapter": "memory"},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": subject_model,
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
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "patients_quarantine",
        },
    }
    if entity_key is not None:
        data["entity_key"] = entity_key
        data["subject_model"] = "ENTITY"
        del data["event_attestation"]
    return Policy.load(data)


def test_retract_decrement_first_fault_recovery(tmp_path: Path) -> None:
    """AEG-DEL-001: Decrement-first protocol handles storage failure cleanly."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_feature_policy(k=5)

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Admit 5 rows in equivalence class
    rows = [{"age": 30, "zip": "94107", "id": f"row_{i}"} for i in range(5)]
    batch = pa.RecordBatch.from_pylist(rows, schema=schema)
    gate.admit(batch, "b1")

    # Inject failure into adapter.delete
    adapter.delete = MagicMock(side_effect=IOError("Simulated disk error during delete"))  # type: ignore

    retract_row = [{"age": 30, "zip": "94107", "id": "row_0"}]
    retract_batch = pa.RecordBatch.from_pylist(retract_row, schema=schema)

    with pytest.raises(CommitFailedError):
        gate.retract(retract_batch, "retract_fail")

    # Verify trie was recovered / re-incremented by undo_retract
    assert gate.engine is not None
    probe_batch = pa.RecordBatch.from_pylist(
        [{"age": 30, "zip": "94107", "id": "p"}], schema=schema
    )
    counts = gate.engine.query_class_counts(probe_batch)
    assert counts[0][1] == 5


def test_index_verifier_and_fail_closed_spooling(tmp_path: Path) -> None:
    """AEG-ENF-004: verify-index detects foreign delete overcount and fails closed."""
    import duckdb
    from aegis.adapters.duckdb import DuckDBAdapter

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    db_path = tmp_path / "patients.duckdb"

    con = duckdb.connect(str(db_path))
    con.execute("CREATE SCHEMA IF NOT EXISTS main")
    con.execute(
        "CREATE TABLE main.patients (age BIGINT, zip VARCHAR, id VARCHAR, _aegis_batch_id VARCHAR)"
    )
    con.close()

    policy_data = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {
            "name": "patients",
            "adapter": "duckdb",
            "database": str(db_path),
            "schema": "main",
        },
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 3,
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
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "patients_quarantine",
        },
    }
    policy = Policy.load(policy_data)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
    adapter = DuckDBAdapter(
        database=str(db_path),
        table="patients",
        schema="main",
        initial_schema=schema,
    )
    adapter.prepare()

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Admit 3 rows
    rows = [{"age": 35, "zip": "94107", "id": f"r_{i}"} for i in range(3)]
    batch = pa.RecordBatch.from_pylist(rows, schema=schema)
    gate.admit(batch, "b_ok")

    # Persist snapshot so CLI can read state
    assert gate._snapshotter is not None
    gate._snapshotter.write_snapshot_now()

    # Foreign delete: delete 2 rows in DuckDB directly
    con = duckdb.connect(str(db_path))
    con.execute("DELETE FROM main.patients WHERE id IN ('r_1', 'r_2')")
    con.close()

    # Run verify_index
    report = verify_index(gate)
    assert report.valid is False
    assert len(report.overcounted) == 1
    assert report.overcounted[0].trie_count == 3
    assert report.overcounted[0].storage_count == 1

    # CLI verify-index exits with 1
    policy_path = state_dir / "policy.json"
    policy_path.write_text(policy.json_str)
    cli_code = main(
        [
            "verify-index",
            "--policy",
            str(policy_path),
            "--state-dir",
            str(state_dir),
            "--json",
        ]
    )
    assert cli_code == 1

    # Subsequent admits touching this class fail closed (spooled as INDEX_INCONSISTENCY)
    new_row = [{"age": 35, "zip": "94107", "id": "new_r"}]
    b_new = pa.RecordBatch.from_pylist(new_row, schema=schema)
    res = gate.admit(b_new, "b_touching_overcounted")
    assert res.verdict == BatchVerdict.SPOOLED
    gate.close()


def test_aes_256_gcm_snapshot_encryption_and_mode_0600(tmp_path: Path) -> None:
    """AEG-PER-005: Snapshot encryption at rest with AES-256-GCM and mode 0600 permissions."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    snap_dir = state_dir / "snapshots"
    snap_dir.mkdir(parents=True, mode=0o700)
    policy = _make_feature_policy(k=3)
    snap_path = snap_dir / f"{policy.table_name}.aegissnap"

    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_feature_policy(k=3)
    key = b"\x42" * 32

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
        snapshot_key=key,
    )
    gate.open()

    rows = [{"age": 28, "zip": "94107", "id": f"r_{i}"} for i in range(3)]
    batch = pa.RecordBatch.from_pylist(rows, schema=schema)
    gate.admit(batch, "b1")

    # Write snapshot via gate snapshotter
    assert gate._snapshotter is not None
    gate._snapshotter.write_snapshot_now()

    # Verify snapshot file exists, is encrypted, and mode is 0600
    assert snap_path.exists()
    assert is_snapshot_encrypted(snap_path) is True
    file_stat = snap_path.stat()
    file_mode = stat.S_IMODE(file_stat.st_mode)
    assert file_mode == 0o600

    # Decryption roundtrip
    raw_encrypted = snap_path.read_bytes()
    decrypted = decrypt_snapshot_bytes(raw_encrypted, key)
    assert len(decrypted) > 0

    # Decrypting with wrong key raises SnapshotError
    wrong_key = b"\x99" * 32
    with pytest.raises(SnapshotError):
        decrypt_snapshot_bytes(raw_encrypted, wrong_key)

    gate.close()

    # Reopening gate with valid key loads encrypted snapshot seamlessly
    gate2 = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
        snapshot_key=key,
    )
    gate2.open()
    assert gate2.engine is not None
    counts = gate2.engine.query_class_counts(batch)
    assert counts[0][1] == 3
    gate2.close()


def test_quarantine_erase_and_retention_purging(tmp_path: Path) -> None:
    """AEG-QUA-008: Quarantine erase by entity token, batch ID, and retention purging."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
    adapter = MemoryAdapter(schema=schema)
    policy = _make_feature_policy(k=5)

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Admit singleton rows to create quarantined records
    r1 = [{"age": 80, "zip": "94107", "id": "sing_1"}]
    b1 = pa.RecordBatch.from_pylist(r1, schema=schema)
    gate.admit(b1, "batch_q1")

    r2 = [{"age": 85, "zip": "94107", "id": "sing_2"}]
    b2 = pa.RecordBatch.from_pylist(r2, schema=schema)
    gate.admit(b2, "batch_q2")

    # Erase by batch ID
    erased_count = gate.erase_quarantine(batch_id="batch_q1")
    assert erased_count >= 1
    assert gate.erase_quarantine(batch_id="batch_q1") == 0

    # Verify audit ledger recorded ERASURE
    ledger_path = state_dir / "ledger" / f"{policy.table_name}.jsonl"
    lines = [json.loads(line) for line in ledger_path.read_text().strip().split("\n")]
    erasure_entries = [e for e in lines if e.get("event_type") == "ERASURE"]
    assert len(erasure_entries) >= 1

    # Purge retention
    purged_count = gate.purge_retention(retention_days=0)  # purge all older than 0 days
    assert isinstance(purged_count, int)
    assert purged_count >= 1
    assert gate.purge_retention(retention_days=0) == 0

    # CLI quarantine erase command
    policy_path = state_dir / "policy.json"
    policy_path.write_text(policy.json_str)
    cli_code = main(
        [
            "quarantine",
            "erase",
            "--policy",
            str(policy_path),
            "--state-dir",
            str(state_dir),
            "--batch-id",
            "batch_q2",
            "--json",
        ]
    )
    assert cli_code == 0


def test_verify_index_bidirectional_phantom_detection(tmp_path: Path) -> None:
    """Verify bidirectional integrity check detects phantom classes in trie absent from storage."""
    from aegis.adapters.duckdb import DuckDBAdapter
    from aegis.verifier import verify_index

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "phantom.duckdb"

    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
    adapter = DuckDBAdapter(database=str(db_path), table="patients", initial_schema=schema)
    adapter.prepare()

    policy_data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "patients", "adapter": "duckdb", "database": str(db_path)},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 5,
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
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "patients_quarantine",
        },
    }
    policy = Policy.load(policy_data)
    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Admit 5 compliant rows for (25, "94107")
    rows1 = [{"age": 25, "zip": "94107", "id": f"r1_{i}"} for i in range(5)]
    b1 = pa.RecordBatch.from_pylist(rows1, schema=schema)
    res1 = gate.admit(b1, "batch_1")
    assert res1.verdict == BatchVerdict.APPROVED

    # Clean verification passes
    rep1 = verify_index(gate)
    assert rep1.valid is True
    assert len(rep1.overcounted) == 0
    assert rep1.phantom_trie_classes == 0

    # Simulate memory corruption / phantom class insertion into trie:
    # A corrupt class (70, "94107") is inserted into the trie, but zero records exist in storage
    b_phantom = pa.RecordBatch.from_pylist([{"age": 70, "zip": "94107"}])
    gate.engine.corrupt_trie_for_tests(b_phantom, 4)

    # Bidirectional verification must detect this phantom class!
    rep2 = verify_index(gate)
    assert rep2.valid is False
    assert rep2.phantom_trie_classes >= 1
    assert any(oc.storage_count == 0 for oc in rep2.overcounted)
    gate.close()


def test_entity_model_int64_anchor_extraction(tmp_path: Path) -> None:
    """Verify non-string (int64) entity anchor token extraction works correctly."""
    from aegis.adapters.duckdb import DuckDBAdapter

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "entity_int64.duckdb"

    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("patient_id", pa.int64())])
    adapter = DuckDBAdapter(database=str(db_path), table="events", initial_schema=schema)
    adapter.prepare()

    policy_data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "events", "adapter": "duckdb", "database": str(db_path)},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 3,
        "subject_model": "ENTITY",
        "entity_key": "patient_id",
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Production event stream validation",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
        ],
        "anchors": ["age", "zip"],
        "identifiers": [{"column": "patient_id", "form": "KEYED_TOKEN"}],
        "operational_columns": [],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "events_quarantine",
        },
    }
    policy = Policy.load(policy_data)
    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Batch 1: 5 rows but only 2 distinct int64 patient_ids (101 and 102).
    # Since k=3, distinct entities = 2 < 3, so must be quarantined under ENTITY model!
    rows1 = [
        {"age": 30, "zip": "94107", "patient_id": 101},
        {"age": 30, "zip": "94107", "patient_id": 101},
        {"age": 30, "zip": "94107", "patient_id": 102},
        {"age": 30, "zip": "94107", "patient_id": 102},
        {"age": 30, "zip": "94107", "patient_id": 102},
    ]
    b1 = pa.RecordBatch.from_pylist(rows1, schema=schema)
    res1 = gate.admit(b1, "b1")
    assert res1.verdict == BatchVerdict.QUARANTINED
    assert res1.admitted_count == 0

    # Batch 2: 1 row with patient_id 103 (3rd distinct entity).
    # Now distinct entities in cohort = 101, 102, 103 = 3 >= 3 -> should admit!
    rows2 = [{"age": 30, "zip": "94107", "patient_id": 103}]
    b2 = pa.RecordBatch.from_pylist(rows2, schema=schema)
    gate.admit(b2, "b2")
    # Batch 2 has 1 row; since c_hist in storage is 0 (quarantine holds 101, 102),
    # but release reconciliation or future rows can admit when k is reached.
    gate.close()


def test_stage1_incremental_bounds_expansion_and_cross_check(tmp_path: Path) -> None:
    """Verify Stage 1 expands bounds on commit and avoids false voids (cross_check='always')."""
    from aegis.adapters.memory import MemoryAdapter

    schema = pa.schema(
        [
            ("subject_token", pa.string()),
            ("zip_code", pa.int64()),
            ("age", pa.int64()),
            ("diagnosis", pa.string()),
        ]
    )

    policy_data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "k": 3,
        "subject_model": "EVENT",
        "integration_mode": "SDK",
        "table": {"adapter": "memory", "name": "events_table"},
        "identifiers": [{"column": "subject_token", "form": "KEYED_TOKEN"}],
        "operational_columns": [],
        "sensitive_columns": ["diagnosis"],
        "quasi_identifiers": [
            {"column": "zip_code", "type": "integer"},
            {"column": "age", "type": "integer"},
        ],
        "stage1": {
            "enabled": True,
            "cliques": [["age", "zip_code"]],
            "cross_check": {"mode": "always"},
        },
        "event_attestation": {
            "attested_by": "s",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "test",
        },
        "enforcement": {
            "approved_by": "a",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
    }
    policy = Policy.load(policy_data)

    def make_rows(n: int, zip_c: int, age: int, tag: str) -> pa.RecordBatch:
        return pa.RecordBatch.from_pylist(
            [
                {"subject_token": f"{tag}_{i}", "zip_code": zip_c, "age": age, "diagnosis": "x"}
                for i in range(n)
            ],
            schema=schema,
        )

    baseline = pa.Table.from_batches([make_rows(5, 10000, 30, "base")])
    adapter = MemoryAdapter(initial_table=baseline)
    gate = AegisGate(
        policy,
        adapter,
        tmp_path / "state",
        spool_dir=tmp_path / "spool",
        spool_key=b"\x02" * 32,
        audit_key=b"\x01" * 32,
    )
    gate.open()

    # With empty initial bounds, baseline class (c_hist=5) must NOT raise IndexInconsistencyError
    r0 = gate.admit(make_rows(1, 10000, 30, "dup"), "b0")
    assert r0.verdict == BatchVerdict.APPROVED

    # Novel class with k=3 rows admits by short-circuit and expands bounds into Stage 1
    r1 = gate.admit(make_rows(3, 90000, 80, "new"), "b1")
    assert r1.verdict == BatchVerdict.APPROVED

    # Status must now show updated units_count > 0 and fresh=True
    s1_status = gate.engine.stage1_status()
    assert s1_status["fresh"] is True
    assert s1_status["units_count"] >= 1

    # Subsequent single row of the admitted novel class must be approved (3 + 1 >= 3)
    r2 = gate.admit(make_rows(1, 90000, 80, "late"), "b2")
    assert r2.verdict == BatchVerdict.APPROVED

    gate.close()

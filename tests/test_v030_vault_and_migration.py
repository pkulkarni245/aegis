"""Verification suite for Aegis v0.3.0 security, vault, (k, l)-diversity, and migration."""

from __future__ import annotations

import datetime
import json
import secrets
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from aegis import _core
from aegis.adapters.base import QuarantineFilter
from aegis.adapters.delta import DeltaAdapter
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.adapters.memory import MemoryAdapter
from aegis.exceptions import ConfigurationError, ProfilerError
from aegis.gate import AegisGate
from aegis.policy import Policy
from aegis.profiler.report import estimate_quarantine_rate
from aegis.reconciler import Reconciler


def _base_policy(
    *,
    k: int = 3,
    age_bin: int = 10,
    age_edges: list[int] | None = None,
    subject_model: str = "EVENT",
    entity_key: str | None = None,
    adapter: str = "memory",
    database: str | None = None,
    encrypted_raw_vault: bool = False,
    l_diversity: dict[str, Any] | None = None,
    sensitive_columns: list[str] | None = None,
    mode: str = "ENFORCE",
    epoch: int = 1,
    require_persistent_audit_key: bool = False,
) -> dict[str, Any]:
    age_gen: dict[str, Any] = {"bin_width": age_bin}
    if age_edges is not None:
        age_gen = {"edges": age_edges}

    tbl_cfg: dict[str, Any] = {"name": "patients", "adapter": adapter}
    if database is not None:
        tbl_cfg["database"] = database

    pol: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": mode,
        "enforcement": {
            "approved_by": "steward@example.org",
            "approved_at": "2026-11-27T00:00:00Z",
            "strict_enforcement": True,
            "require_persistent_audit_key": require_persistent_audit_key,
        },
        "k": k,
        "subject_model": subject_model,
        "integration_mode": "SDK",
        "epoch": epoch,
        "table": tbl_cfg,
        "identifiers": [],
        "quasi_identifiers": [
            {"column": "age", "type": "integer", "generalize": age_gen},
            {
                "column": "zip",
                "type": "string",
                "generalize": {"prefix": 3},
            },
            {
                "column": "occupation",
                "type": "string",
                "normalize": {"case": "preserve"},
                "generalize": {
                    "value_map": {
                        "Nurse": "Healthcare",
                        "Surgeon": "Healthcare",
                        "Teacher": "Education",
                    },
                    "unmapped": "OUT_OF_DOMAIN",
                },
            },
        ],
        "operational_columns": [],
        "sensitive_columns": sensitive_columns or ["diagnosis"],
        "quarantine": {
            "mode": "AUGMENTED",
            "namespace": "aegis_quarantine",
            "retention_days": 30,
            "encrypted_raw_vault": encrypted_raw_vault,
            "vault_window_hours": 168,
        },
    }
    if entity_key is not None:
        pol["entity_key"] = entity_key
        pol["identifiers"] = [{"column": entity_key, "form": "KEYED_TOKEN", "subject": True}]
    elif subject_model == "EVENT":
        pol["event_attestation"] = {
            "attested_by": "steward@example.org",
            "attested_at": "2026-11-27T00:00:00Z",
            "reason": "Independent admission stream",
        }
    if l_diversity is not None:
        pol["l_diversity"] = l_diversity
    return pol


def test_vault_padding_aad_and_window_shredding(tmp_path: Path) -> None:
    """_aegis_raw_vault hides lengths via 256B padding, binds AAD, and honors revoked windows."""
    vault_key = secrets.token_bytes(32)
    spool_key = secrets.token_bytes(32)
    audit_key = secrets.token_bytes(32)
    pol = Policy.load(_base_policy(k=5, encrypted_raw_vault=True, mode="ENFORCE"))

    schema = pa.schema(
        [
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("occupation", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)
    gate = AegisGate(
        pol,
        adapter,
        state_dir=tmp_path / "state",
        spool_key=spool_key,
        audit_key=audit_key,
        vault_key=vault_key,
        vault_key_id="vk-1",
    )
    gate.open()
    try:
        # Short vs long values -> 256B padding hides lengths
        batch = pa.RecordBatch.from_pylist(
            [
                {"age": 87, "zip": "02138", "occupation": "Nurse", "diagnosis": "Flu"},
                {
                    "age": 42,
                    "zip": "94107",
                    "occupation": "Senior Attending Pediatric Neuro-Oncologist",
                    "diagnosis": "Asthma",
                },
            ],
            schema=schema,
        )
        res = gate.admit(batch, "b-vault-1")
        assert res.quarantined_count == 2

        q_tbl = adapter.read_quarantined(QuarantineFilter(state="QUARANTINED", reason=None))
        assert "_aegis_raw_vault" in q_tbl.column_names
        blobs = q_tbl["_aegis_raw_vault"].to_pylist()
        assert all(isinstance(b, str) and len(b) > 256 for b in blobs)
        # Uniform 256B block padding -> identical ciphertext string length
        assert len(blobs[0]) == len(blobs[1])

        # Row-bound AAD prevents swapping ciphertexts across rows
        swapped = q_tbl.to_batches()[0]
        names = list(swapped.schema.names)
        v_idx = names.index("_aegis_raw_vault")
        arrays = list(swapped.columns)
        arrays[v_idx] = pa.array([blobs[1], blobs[0]], type=pa.string())
        tampered_batch = pa.RecordBatch.from_arrays(arrays, schema=swapped.schema)
        assert gate.engine is not None
        with pytest.raises(Exception):
            gate.engine.decrypt_quarantine_vault(tampered_batch, {"vk-1": vault_key})

        # Valid decryption restores exact pre-generalized raw QIs
        dec = gate.engine.decrypt_quarantine_vault(q_tbl.to_batches()[0], {"vk-1": vault_key})
        assert sorted(dec["age"].to_pylist()) == [42, 87]
        assert "02138" in dec["zip"].to_pylist()

        # Window-DEK crypto-shredding blocks decryption of revoked windows
        cur_window = int(datetime.datetime.now(datetime.timezone.utc).timestamp() // (168 * 3600))
        with pytest.raises(Exception):
            gate.engine.decrypt_quarantine_vault(
                q_tbl.to_batches()[0], {"vk-1": vault_key}, [cur_window]
            )
    finally:
        gate.close()


@pytest.mark.parametrize("backend", ["memory", "duckdb", "delta"])
def test_shred_on_release_across_adapters(tmp_path: Path, backend: str) -> None:
    """Releasing quarantined rows atomically sets _aegis_raw_vault = NULL across all adapters."""
    vault_key = secrets.token_bytes(32)
    spool_key = secrets.token_bytes(32)
    audit_key = secrets.token_bytes(32)

    schema = pa.schema(
        [
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("occupation", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    db_file = tmp_path / "test.duckdb"
    if backend == "memory":
        adapter: MemoryAdapter | DuckDBAdapter | DeltaAdapter = MemoryAdapter(schema=schema)
        pol = Policy.load(_base_policy(k=2, adapter="memory", encrypted_raw_vault=True))
    elif backend == "duckdb":
        adapter = DuckDBAdapter(database=str(db_file), table="patients", initial_schema=schema)
        adapter.prepare()
        pol = Policy.load(
            _base_policy(k=2, adapter="duckdb", database=str(db_file), encrypted_raw_vault=True)
        )
    else:
        adapter = DeltaAdapter(
            str(tmp_path / "delta_tbl"), str(tmp_path / "delta_q"), schema=schema
        )
        pol = Policy.load(_base_policy(k=2, adapter="delta", encrypted_raw_vault=True))

    gate = AegisGate(
        pol,
        adapter,
        state_dir=tmp_path / f"state_{backend}",
        spool_key=spool_key,
        audit_key=audit_key,
        vault_key=vault_key,
        vault_key_id="vk-1",
    )
    gate.open()
    try:
        # Row 1 arrives alone -> quarantined with non-null encrypted vault
        b1 = pa.RecordBatch.from_pylist(
            [{"age": 87, "zip": "02138", "occupation": "Nurse", "diagnosis": "Flu"}],
            schema=schema,
        )
        r1 = gate.admit(b1, "b1")
        assert r1.quarantined_count == 1
        q1 = adapter.read_quarantined(QuarantineFilter(state="QUARANTINED", reason=None))
        assert q1["_aegis_raw_vault"][0].as_py() is not None

        # Row 2 in same generalized class -> reaches k=2 across quarantine; reconciler releases both
        b2 = pa.RecordBatch.from_pylist(
            [{"age": 84, "zip": "02139", "occupation": "Surgeon", "diagnosis": "Flu"}],
            schema=schema,
        )
        r2 = gate.admit(b2, "b2")
        assert r2.quarantined_count == 1
        Reconciler(gate).reconcile()

        released = adapter.read_quarantined(QuarantineFilter(state="RELEASED", reason=None))
        assert released.num_rows == 2
        assert all(v is None for v in released["_aegis_raw_vault"].to_pylist())
    finally:
        gate.close()


def test_inline_k_l_diversity_quarantines_below_l(tmp_path: Path) -> None:
    """When l_diversity ENFORCE is active, homogeneous cohorts are held under BELOW_L."""
    spool_key = secrets.token_bytes(32)
    audit_key = secrets.token_bytes(32)
    pol = Policy.load(
        _base_policy(
            k=2,
            mode="ENFORCE",
            l_diversity={"min_l": 2.0, "mode": "ENFORCE"},
            sensitive_columns=["diagnosis"],
        )
    )
    schema = pa.schema(
        [
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("occupation", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)
    gate = AegisGate(pol, adapter, tmp_path / "state", spool_key=spool_key, audit_key=audit_key)
    gate.open()
    try:
        # 2 rows satisfy k=2, but both have same diagnosis -> exp(H)=1.0 < 2.0 -> BELOW_L
        b1 = pa.RecordBatch.from_pylist(
            [
                {"age": 52, "zip": "02138", "occupation": "Nurse", "diagnosis": "Stroke"},
                {"age": 54, "zip": "02139", "occupation": "Surgeon", "diagnosis": "Stroke"},
            ],
            schema=schema,
        )
        r1 = gate.admit(b1, "b1")
        assert r1.quarantined_count == 2
        assert "BELOW_L" in r1.row_reasons.to_pylist()
    finally:
        gate.close()


def test_transition_and_dual_mode_migration_and_replica_sync(tmp_path: Path) -> None:
    """Verify check_policy_transition, PURE_COARSENING, BOUNDARY_SHIFT, & replica reload."""
    db_file = str(tmp_path / "db.duckdb")
    p_narrow = Policy.load(
        _base_policy(k=2, age_bin=10, adapter="duckdb", database=db_file, encrypted_raw_vault=True)
    )
    p_coarse = Policy.load(
        _base_policy(k=2, age_bin=20, adapter="duckdb", database=db_file, encrypted_raw_vault=True)
    )
    p_shift = Policy.load(
        _base_policy(
            k=2,
            age_edges=[0, 65, 85, 110],
            adapter="duckdb",
            database=db_file,
            encrypted_raw_vault=True,
        )
    )

    assert _core.check_policy_transition(p_narrow.json_str, p_narrow.json_str)["transition"] == (
        "IDENTICAL"
    )
    c_rep = _core.check_policy_transition(p_narrow.json_str, p_coarse.json_str)
    assert c_rep["transition"] == "PURE_COARSENING"
    assert c_rep["requires_epoch_cutover"] is False

    b_rep = _core.check_policy_transition(p_narrow.json_str, p_shift.json_str)
    assert b_rep["transition"] == "BOUNDARY_SHIFT"
    assert b_rep["requires_epoch_cutover"] is True

    # Live DuckDB Dual-Mode Migration + Replica StalePolicyEpochError + Dwell Clock Preservation
    vault_key = secrets.token_bytes(32)
    spool_key = secrets.token_bytes(32)
    audit_key = secrets.token_bytes(32)
    schema = pa.schema(
        [
            pa.field("patient_id", pa.string()),
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("occupation", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    db_path = tmp_path / "entity_migrate.duckdb"
    p1 = Policy.load(
        _base_policy(
            k=2,
            age_bin=10,
            subject_model="ENTITY",
            entity_key="patient_id",
            adapter="duckdb",
            database=str(db_path),
            encrypted_raw_vault=True,
        )
    )
    adapter1 = DuckDBAdapter(database=str(db_path), table="patients", initial_schema=schema)
    adapter1.prepare()
    adapter2 = DuckDBAdapter(database=str(db_path), table="patients", initial_schema=schema)
    adapter2.connect()
    state_dir = tmp_path / "shared_state"

    gate1 = AegisGate(
        p1,
        adapter1,
        state_dir,
        spool_key=spool_key,
        audit_key=audit_key,
        vault_key=vault_key,
        vault_key_id="vk-1",
    )
    gate2 = AegisGate(
        p1,
        adapter2,
        state_dir,
        spool_key=spool_key,
        audit_key=audit_key,
        vault_key=vault_key,
        vault_key_id="vk-1",
    )
    gate1.open()
    gate2.open()
    try:
        # Quarantine singletons that merge under shifted edges [0, 85, 95, 110]:
        # pt-q1 age=87 (80-90) and pt-q2 age=91 (90-100) merge into [85-95)
        batch_init = pa.RecordBatch.from_pylist(
            [
                {
                    "patient_id": "tok_pt_00001",
                    "age": 31,
                    "zip": "02138",
                    "occupation": "Nurse",
                    "diagnosis": "A",
                },
                {
                    "patient_id": "tok_pt_00002",
                    "age": 34,
                    "zip": "02139",
                    "occupation": "Surgeon",
                    "diagnosis": "B",
                },
                {
                    "patient_id": "tok_pt_000q1",
                    "age": 87,
                    "zip": "02138",
                    "occupation": "Nurse",
                    "diagnosis": "Stroke",
                },
                {
                    "patient_id": "tok_pt_000q2",
                    "age": 91,
                    "zip": "02139",
                    "occupation": "Surgeon",
                    "diagnosis": "Stroke",
                },
                {
                    "patient_id": "tok_pt_stay1",
                    "age": 18,
                    "zip": "99999",
                    "occupation": "Teacher",
                    "diagnosis": "Cold",
                },
            ],
            schema=schema,
        )
        r_init = gate1.admit(batch_init, "init-batch")
        assert r_init.admitted_count == 2
        assert r_init.quarantined_count == 3

        # Capture original _aegis_quarantined_at for tok_pt_stay1
        q_before = adapter1.read_quarantined(QuarantineFilter(state="QUARANTINED", reason=None))
        stay_ts_before = [
            q_before["_aegis_quarantined_at"][i].as_py()
            for i in range(q_before.num_rows)
            if q_before["age"][i].as_py() == 10
        ][0]

        # 1) BOUNDARY_SHIFT to [0, 85, 95, 110]: decrypts vault -> merges 87 & 91 -> epoch 2!
        p_shift_ent = Policy.load(
            _base_policy(
                k=2,
                age_edges=[0, 85, 95, 110],
                subject_model="ENTITY",
                entity_key="patient_id",
                adapter="duckdb",
                database=str(db_path),
                encrypted_raw_vault=True,
            )
        )
        mig_res = gate1.migrate_policy(p_shift_ent, keyring={"vk-1": vault_key})
        assert mig_res["transition"] == "BOUNDARY_SHIFT"
        assert mig_res["to_epoch"] == 2
        assert mig_res["released_from_quarantine"] == 2
        assert mig_res["remaining_quarantined"] == 1
        assert mig_res["entity_rekeyed"] is True

        # Vault shredded on released rows; dwell timestamp preserved on remaining row
        rel_rows = adapter1.read_quarantined(QuarantineFilter(state="RELEASED", reason=None))
        assert rel_rows.num_rows == 2
        assert all(v is None for v in rel_rows["_aegis_raw_vault"].to_pylist())

        q_after = adapter1.read_quarantined(QuarantineFilter(state="QUARANTINED", reason=None))
        assert q_after.num_rows == 1
        assert q_after["_aegis_quarantined_at"][0].as_py() == stay_ts_before

        # Entity token re-keying check on protected table across epoch 1 vs epoch 2
        pt_rows = (
            adapter1._get_con()
            .cursor()
            .execute("SELECT patient_id, age, _aegis_policy_epoch FROM main.patients")
            .fetchall()
        )
        ep1_pts = [r for r in pt_rows if r[2] == 1]
        ep2_pts = [r for r in pt_rows if r[2] == 2]
        assert len(ep1_pts) == 2
        assert len(ep2_pts) == 2
        assert all(str(r[0]).startswith("tok_e2_") for r in ep2_pts)
        assert not any(str(r[0]).startswith("tok_e2_") for r in ep1_pts)

        # Stale replica gate2 hits StalePolicyEpochError, reloads automatically, and admits!
        b_rep2 = pa.RecordBatch.from_pylist(
            [
                {
                    "patient_id": "tok_pt_rep01",
                    "age": 86,
                    "zip": "02138",
                    "occupation": "Nurse",
                    "diagnosis": "Flu",
                },
                {
                    "patient_id": "tok_pt_rep02",
                    "age": 89,
                    "zip": "02138",
                    "occupation": "Surgeon",
                    "diagnosis": "Flu",
                },
            ],
            schema=schema,
        )
        r_rep2 = gate2.admit(b_rep2, "replica-batch-2")
        assert r_rep2.admitted_count == 2
        assert int(gate2.policy.raw["epoch"]) == 2

        # Inspect aggregates is strictly k-suppressed (zero QI values or class IDs)
        aggs = gate1.inspect_aggregates()
        assert aggs["k_suppressed"] is True
        assert aggs["policy_epoch"] == 2
        assert aggs["total_quarantined_open"] == 1
        dump = json.dumps(aggs)
        assert "Teacher" not in dump and "99999" not in dump

        # Ledger verifies cleanly across batches + EPOCH_CUTOVER
        assert gate1._ledger is not None
        from aegis.ledger.verify import verify_ledger

        rep = verify_ledger(
            state_dir / "ledger" / "patients.jsonl",
            state_dir / "ledger" / "ledger_public_key.pem",
        )
        assert rep.valid is True
    finally:
        gate1.close()
        gate2.close()


def test_profiler_fail_closed_and_strict_audit_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Profiler raises ProfilerError on SQL failures; strict_key requires AEGIS_AUDIT_KEY."""
    con = duckdb.connect(":memory:")
    with pytest.raises(ProfilerError):
        estimate_quarantine_rate(con, "nonexistent_table", ["age"], k=5)

    pol_dict = _base_policy(k=3, mode="ENFORCE", require_persistent_audit_key=True)
    pol = Policy.load(pol_dict)
    schema = pa.schema(
        [
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("occupation", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    monkeypatch.delenv("AEGIS_AUDIT_KEY", raising=False)
    gate = AegisGate(
        pol, MemoryAdapter(schema=schema), tmp_path / "s", spool_key=secrets.token_bytes(32)
    )
    with pytest.raises(ConfigurationError, match="AEGIS_AUDIT_KEY"):
        gate.open()


def test_pure_coarsening_migration_rewrite(tmp_path: Path) -> None:
    """PURE_COARSENING atomically rewrites historical rows & rescues matching quarantine."""
    spool_key = secrets.token_bytes(32)
    audit_key = secrets.token_bytes(32)
    schema = pa.schema(
        [
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("occupation", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    db_path = tmp_path / "coarsen.duckdb"
    p1 = Policy.load(_base_policy(k=2, age_bin=10, adapter="duckdb", database=str(db_path)))
    p2 = Policy.load(_base_policy(k=2, age_bin=20, adapter="duckdb", database=str(db_path)))
    adapter = DuckDBAdapter(database=str(db_path), table="patients", initial_schema=schema)
    adapter.prepare()
    gate = AegisGate(p1, adapter, tmp_path / "st", spool_key=spool_key, audit_key=audit_key)
    gate.open()
    try:
        # 2 admitted rows in [20, 30) and 1 quarantined row at age=35 -> [30, 40)
        b = pa.RecordBatch.from_pylist(
            [
                {"age": 22, "zip": "02138", "occupation": "Nurse", "diagnosis": "A"},
                {"age": 28, "zip": "02139", "occupation": "Surgeon", "diagnosis": "B"},
                {"age": 35, "zip": "02137", "occupation": "Nurse", "diagnosis": "C"},
            ],
            schema=schema,
        )
        res = gate.admit(b, "b1")
        assert res.admitted_count == 2
        assert res.quarantined_count == 1

        # PURE_COARSENING bin 10 -> 20 merges [20,30) + [30,40) into [20, 40), releasing age=35!
        mig = gate.migrate_policy(p2)
        assert mig["transition"] == "PURE_COARSENING"
        assert mig["to_epoch"] == 1
        assert mig["migrated_protected_rows"] == 2
        assert mig["released_from_quarantine"] == 1
        assert mig["remaining_quarantined"] == 0
    finally:
        gate.close()

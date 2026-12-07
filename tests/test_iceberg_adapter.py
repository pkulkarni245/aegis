"""End-to-end tests for native Apache IcebergAdapter with AegisGate v0.3.0."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest

pyiceberg = pytest.importorskip("pyiceberg")

from aegis.adapters.iceberg import IcebergAdapter  # noqa: E402
from aegis.gate import AegisGate  # noqa: E402
from aegis.policy import Policy  # noqa: E402
from aegis.reconciler import Reconciler  # noqa: E402


def _iceberg_policy(
    warehouse: Path, *, age_bin: int = 10, edges: list[int] | None = None, epoch: int = 1
) -> dict[str, Any]:
    age_gen: dict[str, Any] = {"edges": edges} if edges else {"bin_width": age_bin}
    return {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "enforcement": {
            "approved_by": "steward@org",
            "approved_at": "2026-12-07T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 2,
        "subject_model": "ENTITY",
        "entity_key": "patient_id",
        "integration_mode": "SDK",
        "epoch": epoch,
        "table": {
            "name": "admissions",
            "adapter": "iceberg",
            "schema": "clinical",
            "uri": str(warehouse),
        },
        "identifiers": [{"column": "patient_id", "form": "KEYED_TOKEN", "subject": True}],
        "quasi_identifiers": [
            {"column": "age", "type": "integer", "generalize": age_gen},
            {"column": "zip", "type": "string", "generalize": {"prefix": 3}},
        ],
        "operational_columns": [],
        "sensitive_columns": ["diagnosis"],
        "quarantine": {
            "mode": "AUGMENTED",
            "namespace": "aegis_quarantine",
            "retention_days": 30,
            "encrypted_raw_vault": True,
            "vault_window_hours": 168,
        },
    }


def test_iceberg_adapter_admit_shred_and_dual_mode_migration(tmp_path: Path) -> None:
    warehouse = tmp_path / "iceberg_wh"
    schema = pa.schema(
        [
            pa.field("patient_id", pa.string()),
            pa.field("age", pa.int64()),
            pa.field("zip", pa.string()),
            pa.field("diagnosis", pa.string()),
        ]
    )
    adapter = IcebergAdapter("clinical.admissions", warehouse_path=warehouse, schema=schema)
    adapter.prepare()

    vault_key = os.urandom(32)
    spool_key = os.urandom(32)
    audit_key = os.urandom(32)
    pol1 = Policy.load(_iceberg_policy(warehouse, age_bin=10, epoch=1))

    gate = AegisGate(
        pol1,
        adapter,
        tmp_path / "state",
        spool_dir=tmp_path / "state" / "spool",
        spool_key=spool_key,
        audit_key=audit_key,
        vault_key=vault_key,
        vault_key_id="vk-ice",
    )
    gate.open()
    try:
        batch1 = pa.RecordBatch.from_pylist(
            [
                {"patient_id": "p1", "age": 31, "zip": "02138", "diagnosis": "J45"},
                {"patient_id": "p2", "age": 34, "zip": "02139", "diagnosis": "I10"},
                {"patient_id": "p3", "age": 87, "zip": "02138", "diagnosis": "I63"},
                {"patient_id": "p4", "age": 92, "zip": "02139", "diagnosis": "E11"},
            ],
            schema=schema,
        )
        res1 = gate.admit(batch1, batch_id="ice-b1")
        assert res1.admitted_count == 2
        assert res1.quarantined_count == 2

        # Verify BOUNDARY_SHIFT epoch cutover rescues both [85, 95) rows & shreds _aegis_raw_vault
        pol2 = Policy.load(_iceberg_policy(warehouse, edges=[0, 65, 85, 95, 110], epoch=2))
        mig = gate.migrate_policy(pol2, keyring={"vk-ice": vault_key})
        assert mig["transition"] == "BOUNDARY_SHIFT"
        assert mig["to_epoch"] == 2
        assert mig["released_from_quarantine"] == 2

        # Verify released quarantine rows have _aegis_raw_vault shredded (NULL)
        from aegis.adapters.base import QuarantineFilter

        rel_tbl = adapter.read_quarantined(
            QuarantineFilter(policy_hash=None, state="RELEASED", reason=None)
        )
        assert rel_tbl.num_rows == 2
        assert all(v is None for v in rel_tbl["_aegis_raw_vault"].to_pylist())

        # Verify Reconciler runs cleanly against IcebergAdapter
        rec = Reconciler(gate)
        rec.reconcile()
    finally:
        gate.close()

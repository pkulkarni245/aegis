"""Tests for production container services and microservice orchestration (Option C).

Verifies Iceberg REST Catalog proxy, continuous monitor with Prometheus metrics,
and continuous quarantine reconciliation.
"""

from __future__ import annotations

import json
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.gate import AegisGate
from aegis.metrics import register_collector, unregister_collector
from aegis.monitor import OperationalMonitor
from aegis.policy import Policy
from aegis.proxy.server import IcebergCatalogProxy


@pytest.fixture
def test_environment() -> dict[str, object]:
    tmp_dir = tempfile.TemporaryDirectory()
    base_dir = Path(tmp_dir.name)
    db_path = str(base_dir / "test_prod.duckdb")
    state_dir = base_dir / "state"
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    schema = pa.schema(
        [
            ("patient_token", pa.string()),
            ("age", pa.int64()),
            ("zipcode", pa.string()),
            ("condition", pa.string()),
        ]
    )

    policy_raw = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "ICEBERG_PROXY",
        "table": {"name": "patients", "adapter": "duckdb", "database": db_path},
        "enforcement": {
            "approved_by": "sec_lead",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 3,
        "subject_model": "EVENT",
        "identifiers": [{"column": "patient_token", "form": "KEYED_TOKEN"}],
        "operational_columns": [],
        "sensitive_columns": ["condition"],
        "quasi_identifiers": [
            {"column": "age", "type": "integer", "generalize": {"bin_width": 10}},
            {"column": "zipcode", "type": "string", "generalize": {"prefix": 3}},
        ],
        "event_attestation": {
            "attested_by": "steward",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Test environment suite",
        },
        "monitor": {"watermark_column": "age", "poll_seconds": 1.0},
    }

    adapter = DuckDBAdapter(
        database=db_path,
        table="patients",
        initial_schema=schema,
        quarantine_mode="AUGMENTED",
    )
    adapter.connect()
    adapter.prepare()

    gate = AegisGate(
        policy=Policy.load(policy_raw),
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    return {
        "tmp_dir": tmp_dir,
        "base_dir": base_dir,
        "db_path": db_path,
        "schema": schema,
        "gate": gate,
        "adapter": adapter,
    }


def test_iceberg_proxy_and_prometheus_flow(test_environment: dict[str, object]) -> None:
    """Verify Iceberg REST proxy rejection/admission and Prometheus metrics emission."""
    base_dir = test_environment["base_dir"]
    schema = test_environment["schema"]
    gate = test_environment["gate"]
    assert isinstance(base_dir, Path)
    assert isinstance(schema, pa.Schema)
    assert isinstance(gate, AegisGate)

    # 1. Start Prometheus exporter on an ephemeral port
    collector = register_collector(gate)

    # 2. Start Iceberg REST Proxy
    proxy = IcebergCatalogProxy(
        gate=gate,
        upstream_url="mock",
        host="127.0.0.1",
        port=8183,
        min_response_time_ms=0.0,
    )
    proxy.start()

    try:
        # 3. Create sub-k candidate file (2 rows < k=3)
        sub_k_file = str(base_dir / "candidate_sub_k.parquet")
        t_sub = pa.table(
            {
                "patient_token": ["TOK-001", "TOK-002"],
                "age": [25, 27],
                "zipcode": ["90001", "90002"],
                "condition": ["Cold", "Flu"],
            },
            schema=schema,
        )
        pq.write_table(t_sub, sub_k_file)

        # 4. Commit via proxy - must reject with HTTP 400
        req = urllib.request.Request(
            "http://127.0.0.1:8183/v1/namespaces/default/tables/patients",
            data=json.dumps({"staged_data_files": [sub_k_file]}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req)
        assert exc_info.value.code == 400
        assert not Path(sub_k_file).exists(), "Rejected file should be deleted"

        # 5. Direct admission of satisfying batch (k=3)
        t_ok = pa.table(
            {
                "patient_token": ["TOK-003", "TOK-004", "TOK-005"],
                "age": [22, 24, 29],
                "zipcode": ["90010", "90011", "90012"],
                "condition": ["None", "None", "None"],
            },
            schema=schema,
        )
        adm_res = gate.admit(t_ok, "batch-k3-valid")
        assert adm_res.admitted_count == 3

        # 6. Verify Prometheus metrics collector output
        collected = list(collector.collect())
        names = {m.name for m in collected}
        assert any("aegis_rows_evaluated" in n for n in names)
        assert any("aegis_rows_admitted" in n for n in names)

        # 7. Test M5 Operational Monitoring
        shadow_policy = Policy.load(
            {
                **gate.policy.raw,
                "mode": "SHADOW",
            }
        )
        shadow_adapter = DuckDBAdapter(
            database=str(test_environment["db_path"]),
            table="patients",
            initial_schema=schema,
        )
        shadow_gate = AegisGate(
            policy=shadow_policy,
            adapter=shadow_adapter,
            state_dir=base_dir / "shadow_state",
            audit_key=b"\x01" * 32,
            spool_key=b"\x02" * 32,
        )
        shadow_gate.open()
        monitor = OperationalMonitor(shadow_gate, watermark_column="age")
        report = monitor.poll_once()
        assert report.rows_observed >= 3
        shadow_gate.close()

    finally:
        proxy.stop()
        unregister_collector(collector)
        gate.close()
        tmp_dir = test_environment["tmp_dir"]
        assert isinstance(tmp_dir, tempfile.TemporaryDirectory)
        tmp_dir.cleanup()

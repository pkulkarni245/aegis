"""End-to-End Production Services Demonstration for Aegis (v0.2.0).

Demonstrates the containerized service stack:
1. Iceberg REST Catalog Proxy Gateway (AEG-ADP-021) intercepting table commits.
2. Mode M5 Operational Monitoring (AEG-MODE-005) with Prometheus exporter (AEG-OBS-001).
3. Background Quarantine Reconciler daemon (AEG-QUA-006, LLR-REC-001..004).
"""

from __future__ import annotations

import json
import logging
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.gate import AegisGate
from aegis.metrics import register_collector, unregister_collector
from aegis.monitor import OperationalMonitor
from aegis.policy import Policy
from aegis.proxy.server import IcebergCatalogProxy
from aegis.reconciler import Reconciler
from prometheus_client import start_http_server

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("aegis.demo")


def make_demo_policy(
    db_path: str,
    table_name: str = "patients",
    k: int = 3,
    mode: str = "ENFORCE",
) -> Policy:
    """Construct an approved policy for the demonstration."""
    raw: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": mode,
        "integration_mode": "ICEBERG_PROXY",
        "table": {
            "name": table_name,
            "adapter": "duckdb",
            "database": db_path,
        },
        "enforcement": {
            "approved_by": "data_officer@hospital.org",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": "EVENT",
        "identifiers": [
            {
                "column": "patient_token",
                "form": "KEYED_TOKEN",
            }
        ],
        "operational_columns": [],
        "sensitive_columns": ["condition"],
        "quasi_identifiers": [
            {
                "column": "age",
                "type": "integer",
                "generalize": {"bin_width": 10},
            },
            {
                "column": "zipcode",
                "type": "string",
                "generalize": {"prefix": 3},
            },
        ],
        "event_attestation": {
            "attested_by": "data_steward",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Production services demo execution",
        },
        "monitor": {
            "watermark_column": "age",
            "poll_seconds": 5.0,
        },
    }
    return Policy.load(raw)


def run_demo() -> int:
    """Execute complete demonstration verifying all microservices."""
    logger.info("=== Starting Aegis Production Services Demonstration (v0.2.0) ===")

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = str(tmp_dir / "production.duckdb")
        state_dir = tmp_dir / "state"
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

        # Keys
        audit_key = b"\x01" * 32
        spool_key = b"\x02" * 32

        policy = make_demo_policy(db_path, k=3)
        schema = pa.schema(
            [
                ("patient_token", pa.string()),
                ("age", pa.int64()),
                ("zipcode", pa.string()),
                ("condition", pa.string()),
            ]
        )

        adapter = DuckDBAdapter(
            database=db_path,
            table="patients",
            initial_schema=schema,
            quarantine_mode="AUGMENTED",
        )
        adapter.connect()
        adapter.prepare()

        gate = AegisGate(
            policy=policy,
            adapter=adapter,
            state_dir=state_dir,
            audit_key=audit_key,
            spool_key=spool_key,
        )
        gate.open()

        # ---------------------------------------------------------------------
        # 1. Prometheus Metrics Exporter Integration
        # ---------------------------------------------------------------------
        logger.info("--- Step 1: Initializing Prometheus Metrics Exporter ---")
        metrics_port = 9199
        collector = register_collector(gate)
        start_http_server(metrics_port)
        logger.info("Prometheus metrics server active on port %d", metrics_port)

        # ---------------------------------------------------------------------
        # 2. Iceberg REST Catalog Proxy Gateway
        # ---------------------------------------------------------------------
        logger.info("--- Step 2: Starting Iceberg REST Catalog Proxy Gateway ---")
        proxy = IcebergCatalogProxy(
            gate=gate,
            upstream_url="mock",
            host="127.0.0.1",
            port=8181,
            min_response_time_ms=10.0,
        )
        proxy.start()
        logger.info("Iceberg REST Proxy listening on http://127.0.0.1:8181")

        # Create sub-k parquet file (2 rows < k=3)
        sub_k_parquet = str(tmp_dir / "sub_k.parquet")
        t_sub = pa.table(
            {
                "patient_token": ["TOK-AAAA1111", "TOK-BBBB2222"],
                "age": [32, 34],  # both bin to [30, 40)
                "zipcode": ["94102", "94103"],  # both prefix to "941"
                "condition": ["Asthma", "Diabetes"],
            },
            schema=schema,
        )
        pq.write_table(t_sub, sub_k_parquet)

        # Submit CommitTableRequest through the Proxy
        commit_payload = {
            "identifier": {"namespace": ["default"], "name": "patients"},
            "requirements": [],
            "updates": [
                {
                    "action": "add-snapshot",
                    "snapshot": {
                        "snapshot-id": 1001,
                        "manifest-list": "s3://warehouse/snap-1001.avro",
                    },
                }
            ],
            "staged_data_files": [sub_k_parquet],
        }

        req_data = json.dumps(commit_payload).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:8181/v1/namespaces/default/tables/patients",
            data=req_data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        logger.info("Evaluating sub-k batch via Iceberg Proxy (expecting HTTP 400)...")
        try:
            urllib.request.urlopen(req)
            raise AssertionError("Expected HTTP 400 rejection for sub-k batch!")
        except urllib.error.HTTPError as e:
            assert e.code == 400, f"Expected HTTP 400 but received {e.code}"
            err_body = json.loads(e.read().decode("utf-8"))
            err_msg = err_body.get("error", {}).get("message", str(err_body))
            logger.info("Sub-k commit successfully blocked by proxy: %s", err_msg)
            assert "k-anonymity" in err_msg.lower() or "privacy" in err_msg.lower()

        # ---------------------------------------------------------------------
        # 3. Admitting Complementary Batch to Reach k=3
        # ---------------------------------------------------------------------
        logger.info("--- Step 3: Direct Stream Admission to Satisfy k=3 ---")
        t_adm = pa.table(
            {
                "patient_token": ["TOK-CCCC3333", "TOK-DDDD4444", "TOK-EEEE5555"],
                "age": [31, 35, 38],  # bin [30, 40)
                "zipcode": ["94105", "94107", "94109"],  # prefix "941"
                "condition": ["Hypertension", "Flu", "Allergy"],
            },
            schema=schema,
        )
        res_adm = gate.admit(t_adm, "batch-adm-001")
        logger.info(
            "Admitted batch verdict: %s (admitted=%d, quarantined=%d)",
            res_adm.verdict.value,
            res_adm.admitted_count,
            res_adm.quarantined_count,
        )
        assert res_adm.admitted_count == 3

        # ---------------------------------------------------------------------
        # 4. Background Quarantine Reconciliation
        # ---------------------------------------------------------------------
        logger.info("--- Step 4: Running Background Quarantine Reconciler ---")
        reconciler = Reconciler(gate)
        reconcile_results = reconciler.reconcile()
        released_rows = sum(r.admitted_count for r in reconcile_results)
        logger.info(
            "Reconciled classes: %d, released rows: %d",
            len(reconcile_results),
            released_rows,
        )

        # ---------------------------------------------------------------------
        # 5. Scrape and Verify Prometheus Metrics Endpoint
        # ---------------------------------------------------------------------
        logger.info("--- Step 5: Scraping Live Prometheus Metrics Endpoint ---")
        metrics_req = urllib.request.urlopen(f"http://127.0.0.1:{metrics_port}/metrics")
        metrics_content = metrics_req.read().decode("utf-8")
        assert "aegis_rows_evaluated_total" in metrics_content
        assert "aegis_rows_admitted_total" in metrics_content
        logger.info("Prometheus endpoint verified successfully. Sample scraped line:")
        for line in metrics_content.splitlines():
            if line.startswith("aegis_rows_evaluated_total"):
                logger.info("  %s", line)
            elif line.startswith("aegis_rows_admitted_total"):
                logger.info("  %s", line)

        # ---------------------------------------------------------------------
        # 6. Mode M5 Operational Monitor Shadow Poll
        # ---------------------------------------------------------------------
        logger.info("--- Step 6: Mode M5 Operational Monitoring Shadow Poll ---")
        shadow_policy = make_demo_policy(db_path, k=3, mode="SHADOW")
        shadow_gate = AegisGate(
            policy=shadow_policy,
            adapter=DuckDBAdapter(database=db_path, table="patients", initial_schema=schema),
            state_dir=tmp_dir / "shadow_state",
            audit_key=audit_key,
            spool_key=spool_key,
        )
        shadow_gate.open()
        monitor = OperationalMonitor(shadow_gate, watermark_column="age")
        report = monitor.poll_once()
        logger.info("M5 Shadow Monitoring Report: %s", json.dumps(report.to_dict(), indent=2))
        shadow_gate.close()

        # ---------------------------------------------------------------------
        # 7. Clean Shutdown
        # ---------------------------------------------------------------------
        logger.info("--- Step 7: Clean Shutdown of Demonstration Services ---")
        proxy.stop()
        unregister_collector(collector)
        gate.close()
        adapter.close()

        logger.info("=== Demonstration Completed Successfully ===")
        return 0


if __name__ == "__main__":
    raise SystemExit(run_demo())

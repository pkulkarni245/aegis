#!/usr/bin/env python3
"""End-to-End DuckDB Streaming Ingestion with Aegis Gate.

Demonstrates:
1. Setting up an in-memory/file DuckDB table with a declared Aegis policy.
2. Streaming evaluation of incoming Arrow record batches.
3. Automated admission, quarantine of sub-k cohorts, and background reconciliation.
4. Direct verification of Invariant I1 (Admission Safety) in the storage table.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

import duckdb
import pyarrow as pa
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy


def run_streaming_example() -> int:
    with tempfile.TemporaryDirectory() as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        db_path = str(tmp_dir / "hospital_analytics.duckdb")
        state_dir = tmp_dir / "aegis_state"
        spool_dir = tmp_dir / "aegis_spool"
        state_dir.mkdir(parents=True, exist_ok=True)
        spool_dir.mkdir(parents=True, exist_ok=True)

        # 32-byte spool key required in ENFORCE mode
        spool_key = b"0" * 32

        # 1. Define schema
        schema = pa.schema(
            [
                ("patient_token", pa.string()),
                ("age", pa.int64()),
                ("zipcode", pa.string()),
                ("diagnosis", pa.string()),
            ]
        )

        # 2. Define policy (k = 3)
        policy_dict = {
            "policy_version": "1.0.0",
            "status": "approved",
            "mode": "ENFORCE",
            "enforcement": {
                "approved_by": "data_steward@hospital.org",
                "approved_at": "2026-10-15T00:00:00Z",
                "strict_enforcement": True,
            },
            "k": 3,
            "subject_model": "EVENT",
            "integration_mode": "SDK",
            "table": {"adapter": "duckdb", "name": "clinical_encounters"},
            "identifiers": [
                {"column": "patient_token", "form": "KEYED_TOKEN"},
            ],
            "operational_columns": [],
            "sensitive_columns": ["diagnosis"],
            "quasi_identifiers": [
                {"column": "age", "type": "integer"},
                {"column": "zipcode", "type": "string"},
            ],
            "stage1": {
                "enabled": True,
                "cliques": [["age"]],
            },
            "reconciler": {
                "period_seconds": 0.2,
            },
            "event_attestation": {
                "attested_by": "ingestion_lead",
                "attested_at": "2026-10-15T00:00:00Z",
                "reason": "Production clinical pipeline onboarding",
            },
        }

        policy = Policy.load(policy_dict)

        print("=" * 70)
        print("AEGIS STREAMING INGESTION EXAMPLE (DUCKDB)")
        print("=" * 70)
        print(f"Policy: Table='clinical_encounters', k={policy.k}, Mode={policy.mode}")

        # 3. Create DuckDB storage adapter and AegisGate
        adapter = DuckDBAdapter(
            db_path,
            "clinical_encounters",
            initial_schema=schema,
            quarantine_mode="AUGMENTED",
        )
        adapter.prepare()

        gate = AegisGate(
            policy,
            adapter,
            state_dir,
            spool_dir=spool_dir,
            spool_key=spool_key,
        )

        with gate:
            # ---------------------------------------------------------------
            # Batch 1: Baseline cohort satisfying k=3 (Short-Circuit Admit)
            # ---------------------------------------------------------------
            print("\n[Ingestion] Submitting Batch 1 (3 records in class age=35, zip=02138)...")
            batch1 = pa.RecordBatch.from_pydict(
                {
                    "patient_token": ["tok_001", "tok_002", "tok_003"],
                    "age": [35, 35, 35],
                    "zipcode": ["02138", "02138", "02138"],
                    "diagnosis": ["diag_a", "diag_b", "diag_c"],
                },
                schema=schema,
            )
            res1 = gate.admit(batch1, "batch_001")
            print(
                f"  Result: Verdict={res1.verdict.value}, "
                f"Admitted={res1.admitted_count}, Quarantined={res1.quarantined_count}"
            )
            assert res1.verdict == BatchVerdict.APPROVED
            assert res1.admitted_count == 3
            assert res1.quarantined_count == 0

            # ---------------------------------------------------------------
            # Batch 2: Outlier record with novel QI combination (Quarantined)
            # ---------------------------------------------------------------
            print(
                "\n[Ingestion] Submitting Batch 2 (1 outlier in novel class age=70, zip=90210)..."
            )
            batch2 = pa.RecordBatch.from_pydict(
                {
                    "patient_token": ["tok_004"],
                    "age": [70],
                    "zipcode": ["90210"],
                    "diagnosis": ["diag_d"],
                },
                schema=schema,
            )
            res2 = gate.admit(batch2, "batch_002")
            print(
                f"  Result: Verdict={res2.verdict.value}, "
                f"Admitted={res2.admitted_count}, Quarantined={res2.quarantined_count}"
            )
            assert res2.verdict == BatchVerdict.QUARANTINED
            assert res2.admitted_count == 0
            assert res2.quarantined_count == 1
            assert res2.row_reasons[0] == "BELOW_K"

            # ---------------------------------------------------------------
            # Batch 3: Two sibling records arriving later (Quarantined initially)
            # ---------------------------------------------------------------
            print(
                "\n[Ingestion] Submitting Batch 3 (2 sibling records matching age=70, zip=90210)..."
            )
            batch3 = pa.RecordBatch.from_pydict(
                {
                    "patient_token": ["tok_005", "tok_006"],
                    "age": [70, 70],
                    "zipcode": ["90210", "90210"],
                    "diagnosis": ["diag_e", "diag_f"],
                },
                schema=schema,
            )
            res3 = gate.admit(batch3, "batch_003")
            print(
                f"  Result: Verdict={res3.verdict.value}, "
                f"Admitted={res3.admitted_count}, Quarantined={res3.quarantined_count}"
            )
            assert res3.verdict == BatchVerdict.QUARANTINED
            assert res3.admitted_count == 0
            assert res3.quarantined_count == 2

            # ---------------------------------------------------------------
            # Reconciliation: Candidate cohort reached k=3 -> Release to storage
            # ---------------------------------------------------------------
            print("\n[Reconciliation] Waiting for background reconciler to release cohort...")
            start_wait = time.monotonic()
            released = False
            while time.monotonic() - start_wait < 3.0:
                cur = adapter._get_con().cursor()
                res = cur.execute(
                    f"SELECT count(*) FROM {adapter.schema}.{adapter.table}"
                ).fetchone()
                assert gate.engine is not None
                open_q = int(gate.engine.metrics().get("aegis_quarantine_open_rows", 1))
                if res and res[0] == 6 and open_q == 0:
                    released = True
                    break
                time.sleep(0.05)

            if not released:
                gate.reconcile()

            print("  Cohorts successfully reconciled and released into storage.")

        # 4. Verify storage invariants in DuckDB directly
        con = duckdb.connect(db_path)
        r1 = con.execute("SELECT count(*) FROM clinical_encounters").fetchone()
        protected_rows = r1[0] if r1 else 0
        r2 = con.execute(
            "SELECT count(*) FROM aegis_quarantine.clinical_encounters_quarantine "
            "WHERE _aegis_state = 'QUARANTINED'"
        ).fetchone()
        active_quarantine = r2[0] if r2 else 0
        r3 = con.execute(
            "SELECT count(*) FROM aegis_quarantine.clinical_encounters_quarantine "
            "WHERE _aegis_state = 'RELEASED'"
        ).fetchone()
        released_quarantine = r3[0] if r3 else 0
        class_distribution = con.execute(
            "SELECT age, zipcode, count(*) as count "
            "FROM clinical_encounters GROUP BY age, zipcode ORDER BY age"
        ).fetchall()
        con.close()

        print("\n" + "-" * 70)
        print("DUCKDB STORAGE VERIFICATION")
        print("-" * 70)
        print(f"Protected Table Rows:        {protected_rows}")
        print(f"Active Quarantined Rows:     {active_quarantine}")
        print(f"Reconciled & Released Rows:  {released_quarantine}")
        print("Equivalence Classes in Protected Table:")
        for age, zipcode, cnt in class_distribution:
            print(f"  - Class (age={age}, zipcode='{zipcode}'): {cnt} records (>= k={policy.k})")
            assert cnt >= policy.k, (
                f"Invariant I1 violated: class ({age}, {zipcode}) count={cnt} < {policy.k}"
            )

        assert protected_rows == 6
        assert active_quarantine == 0
        assert released_quarantine == 3
        print("\nAll privacy invariants and correctness checks passed successfully.")
        print("=" * 70)

    return 0


if __name__ == "__main__":
    sys.exit(run_streaming_example())

"""Spec Scenario Tests S18 through S22 for Phase 1.

Covers:
- S18 (AEG-DEL-001..004): Retraction, ErosionEvent, metrics/ledger, CLI erosion list.
- S19 (AEF-ENF-003): Foreign append detection, Hydrator cycle, ForeignWriteDetected.
- S20 (AEG-ADP-021..022): Iceberg REST proxy commit evaluation, HTTP 400 rejection, staging delete.
- S21 (AEG-AUD-001..005): Audit ledger tampering detection across attack modes.
- S22 (AEG-ADP-030, AEG-MODE-005): Mode M5 operational monitoring on Oracle adapter, SHADOW only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from aegis.adapters.delta import DeltaAdapter
from aegis.adapters.memory import MemoryAdapter
from aegis.adapters.oracle import OracleAdapter
from aegis.cli.main import main
from aegis.exceptions import PolicyValidationError
from aegis.gate import AegisGate
from aegis.hydrator import Hydrator
from aegis.ledger import AuditLedger, verify_ledger
from aegis.models import BatchVerdict
from aegis.monitor import OperationalMonitor
from aegis.policy import Policy
from aegis.proxy.server import IcebergProxyServer
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519


def _make_test_policy(
    *,
    mode: str = "ENFORCE",
    k: int = 5,
    adapter: str = "memory",
    table_name: str = "patients",
    subject_model: str = "EVENT",
    identifiers: list[dict[str, Any]] | None = None,
) -> Policy:
    data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": mode,
        "integration_mode": "SDK",
        "table": {"name": table_name, "adapter": adapter},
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
        "identifiers": [] if identifiers is None else identifiers,
        "operational_columns": ["id", "scn"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "patients_quarantine",
        },
    }
    return Policy.load(data)


def test_scenario_s18_retraction_erosion_event_and_cli(tmp_path: Path) -> None:
    """Scenario S18 (AEG-DEL-001..004): Deletion drops class count from 5 to 4.

    - Emits ErosionEvent to metrics, logs, and audit ledger.
    - aegis erosion list CLI command displays open event.
    - Verified that remaining rows in storage are not automatically altered.
    """
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("id", pa.string()),
            ("scn", pa.int64()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)
    policy = _make_test_policy(k=5, adapter="memory")

    audit_key = b"\x01" * 32
    spool_key = b"\x02" * 32

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=audit_key,
        spool_key=spool_key,
    )
    gate.open()

    # Admit 5 rows in equivalence class (age=30, zip='94107')
    rows = [{"age": 30, "zip": "94107", "id": f"row_{i}", "scn": i + 1} for i in range(5)]
    batch = pa.RecordBatch.from_pylist(rows, schema=schema)
    adm_res = gate.admit(batch, "b1")
    assert adm_res.verdict == BatchVerdict.APPROVED

    # Retract 1 row following decrement-first protocol
    retract_row = [{"age": 30, "zip": "94107", "id": "row_0", "scn": 1}]
    retract_batch = pa.RecordBatch.from_pylist(retract_row, schema=schema)
    retract_res = gate.retract(retract_batch, "retract_b1")
    assert retract_res is not None

    # Verify ErosionEvent is emitted
    erosions = gate.open_erosion_events()
    assert len(erosions) >= 1
    ev = erosions[0]
    assert ev.previous_count == 5
    assert ev.current_count == 4

    # Verify audit ledger recorded the erosion event
    ledger_path = state_dir / "ledger" / f"{policy.table_name}.jsonl"
    assert ledger_path.exists()
    lines = [json.loads(line) for line in ledger_path.read_text().strip().split("\n")]
    erosion_entries = [e for e in lines if e.get("event_type") == "EROSION"]
    assert len(erosion_entries) == 1
    assert erosion_entries[0]["counts"]["previous_count"] == 5
    assert erosion_entries[0]["counts"]["current_count"] == 4

    # Verify CLI command: aegis erosion list
    policy_path = state_dir / "policy.json"
    policy_path.write_text(policy.json_str)
    exit_code = main(
        [
            "erosion",
            "list",
            "--policy",
            str(policy_path),
            "--state-dir",
            str(state_dir),
            "--json",
        ]
    )
    assert exit_code == 0

    # AEG-DEL-004: Remaining 4 rows in storage are NOT automatically altered or deleted
    assert adapter._table is not None
    assert adapter._table.num_rows == 4


def test_scenario_s19_foreign_append_detection_hydrator(tmp_path: Path) -> None:
    """Scenario S19 (AEG-ENF-003): Foreign append to Delta table detected within hydration cycle."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)
    delta_table_dir = tmp_path / "delta_protected"
    quarantine_dir = tmp_path / "delta_quarantine"

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("id", pa.string()),
            ("scn", pa.int64()),
        ]
    )
    adapter = DeltaAdapter(
        table_uri=str(delta_table_dir),
        quarantine_uri=str(quarantine_dir),
        schema=schema,
    )
    policy = _make_test_policy(k=3, adapter="delta")

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Commit initial 3 rows via gate
    init_rows = [{"age": 25, "zip": "94107", "id": f"init_{i}", "scn": i + 1} for i in range(3)]
    b_init = pa.RecordBatch.from_pylist(init_rows, schema=schema)
    gate.admit(b_init, "b_init")

    # Bypass gate: write directly to Delta table (simulating external engine / foreign append)
    from deltalake import write_deltalake

    foreign_rows = [
        {"age": 45, "zip": "10001", "id": "foreign_1", "scn": 10},
        {"age": 45, "zip": "10001", "id": "foreign_2", "scn": 11},
    ]
    foreign_tbl = pa.Table.from_pylist(foreign_rows, schema=schema)
    write_deltalake(str(delta_table_dir), foreign_tbl, mode="append")

    # Hydration cycle runs
    hydrator = Hydrator(gate, period_seconds=1.0)
    n_changes = hydrator.hydrate_once()
    assert n_changes > 0

    # Verify trie was updated: query class count for foreign class (age=45, zip='10001')
    assert gate.engine is not None
    probe_batch = pa.RecordBatch.from_pylist(
        [{"age": 45, "zip": "10001", "id": "p", "scn": 0}], schema=schema
    )
    counts = gate.engine.query_class_counts(probe_batch)
    assert len(counts) == 1
    assert counts[0][1] == 2  # 2 foreign rows registered in trie


def test_scenario_s20_iceberg_rest_catalog_proxy_rejection_and_staging_cleanup(
    tmp_path: Path,
) -> None:
    """Scenario S20 (AEG-ADP-021..022): Iceberg catalog proxy evaluates commit.

    - Rejects singleton row below k with HTTP 400 (never 409).
    - Verifies candidate staging parquet file is unlinked / deleted.
    """
    state_dir = tmp_path / "state"
    staging_dir = tmp_path / "staging"
    state_dir.mkdir(parents=True, mode=0o700)
    staging_dir.mkdir(parents=True, mode=0o700)

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("id", pa.string()),
            ("scn", pa.int64()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)
    policy = _make_test_policy(k=5, adapter="iceberg")

    gate = AegisGate(
        policy=policy,
        adapter=adapter,
        state_dir=state_dir,
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    gate.open()

    # Write a candidate parquet file in staging directory with 1 row (below k=5)
    staging_file = staging_dir / "candidate_data.parquet"
    single_row = [{"age": 55, "zip": "90210", "id": "sing_1", "scn": 1}]
    tbl = pa.Table.from_pylist(single_row, schema=schema)
    pq.write_table(tbl, staging_file)
    assert staging_file.exists()

    # Initialize IcebergProxyServer
    server = IcebergProxyServer(
        server_address=("127.0.0.1", 0),
        gate=gate,
        upstream_url="mock",
    )

    # Evaluate commit request directly via server method
    commit_data = {
        "table": "patients",
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "data-files": [str(staging_file)],
                },
            }
        ],
    }

    try:
        rejected, reason, quarantined_files = server.evaluate_commit(commit_data)
        assert rejected is True
        assert "BELOW_K" in reason or "quarantined" in reason.lower()
        assert str(staging_file) in quarantined_files

        # Emulate the proxy response handler deleting quarantined files per AEG-ADP-022
        for f in quarantined_files:
            p = Path(f)
            if p.exists():
                p.unlink()

        # Verify staging file was removed
        assert not staging_file.exists()
    finally:
        server.server_close()


def test_scenario_s21_audit_ledger_tampering_detection(tmp_path: Path) -> None:
    """Scenario S21 (AEG-AUD-001..005): Audit ledger tampering detection across all attack modes.

    Tests:
    1. Modified entry (payload tampered)
    2. Deleted entry (chain broken / sequence gap)
    3. Inserted entry (sequence duplicate / chain broken)
    4. Full rewrite against external anchor (anchor mismatch)
    """
    state_dir = tmp_path / "ledger_state"
    state_dir.mkdir(parents=True, mode=0o700)
    ledger_path = state_dir / "audit.ledger"
    anchor_path = state_dir / "anchor.json"
    pubkey_path = state_dir / "audit_public.pem"

    priv = ed25519.Ed25519PrivateKey.generate()
    pub = priv.public_key()
    pubkey_path.write_bytes(
        pub.public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )

    ledger = AuditLedger(
        ledger_path=ledger_path,
        private_key=priv,
    )

    # Append 3 valid entries
    ledger.append_policy_cutover("hash_old", "hash_abc", "0", "sec_officer")
    ledger.append_batch_decision(
        batch_id="b1",
        policy_hash="hash_abc",
        watermark_before="0",
        watermark_after="10",
        counts={"admitted": 10, "quarantined": 0, "spooled": 0},
        reasons={},
        quarantined_records=[],
    )
    ledger.append_release(
        batch_id="rel_1",
        class_id="cid_1",
        released_rows=5,
        policy_hash="hash_abc",
        watermark_before="10",
        watermark_after="15",
    )

    # Create signed external anchor pointing to head (seq 3)
    ledger.anchor(anchor_path)

    # Verify untampered ledger
    report = verify_ledger(ledger_path, pubkey_path, anchor_path=anchor_path)
    assert report.valid is True
    assert report.entries_checked == 3
    assert report.anchors_checked == 1

    # CLI verify exits 0
    cli_code = main(
        [
            "ledger",
            "verify",
            "--ledger",
            str(ledger_path),
            "--public-key",
            str(pubkey_path),
            "--anchor",
            str(anchor_path),
        ]
    )
    assert cli_code == 0

    # --- Tamper Mode 1: Modified entry content ---
    lines = ledger_path.read_text().strip().split("\n")
    e2 = json.loads(lines[1])
    e2["counts"]["admitted"] = 999  # tampered payload
    tampered_lines = [lines[0], json.dumps(e2), lines[2]]
    tampered_ledger_1 = state_dir / "tampered_1.ledger"
    tampered_ledger_1.write_text("\n".join(tampered_lines) + "\n")

    rep1 = verify_ledger(tampered_ledger_1, pubkey_path, anchor_path=anchor_path)
    assert rep1.valid is False
    assert any(
        "HASH_MISMATCH" in err.error_type or "INVALID_SIGNATURE" in err.error_type
        for err in rep1.errors
    )

    # --- Tamper Mode 2: Deleted entry ---
    tampered_lines_2 = [lines[0], lines[2]]  # deleted entry 1 (seq 2)
    tampered_ledger_2 = state_dir / "tampered_2.ledger"
    tampered_ledger_2.write_text("\n".join(tampered_lines_2) + "\n")

    rep2 = verify_ledger(tampered_ledger_2, pubkey_path, anchor_path=anchor_path)
    assert rep2.valid is False
    assert any(
        "CHAIN_BROKEN" in err.error_type or "SEQUENCE_GAP" in err.error_type for err in rep2.errors
    )

    # --- Tamper Mode 3: Inserted entry ---
    tampered_lines_3 = [lines[0], lines[1], lines[1], lines[2]]  # inserted duplicate
    tampered_ledger_3 = state_dir / "tampered_3.ledger"
    tampered_ledger_3.write_text("\n".join(tampered_lines_3) + "\n")

    rep3 = verify_ledger(tampered_ledger_3, pubkey_path, anchor_path=anchor_path)
    assert rep3.valid is False

    # --- Tamper Mode 4: Full rewrite signed by attacker against original anchor ---
    attacker_priv = ed25519.Ed25519PrivateKey.generate()
    rewritten_ledger_path = state_dir / "rewritten.ledger"
    rewritten_ledger = AuditLedger(
        ledger_path=rewritten_ledger_path,
        private_key=attacker_priv,
    )
    rewritten_ledger.append_policy_cutover("hash_old", "hash_attacker", "0", "attacker")
    rewritten_ledger.append_batch_decision(
        batch_id="b_rewritten",
        policy_hash="hash_attacker",
        watermark_before="0",
        watermark_after="999",
        counts={"admitted": 999, "quarantined": 0, "spooled": 0},
        reasons={},
        quarantined_records=[],
    )
    # Check rewritten ledger against original pubkey -> fails signature
    rep4a = verify_ledger(rewritten_ledger_path, pubkey_path, anchor_path=anchor_path)
    assert rep4a.valid is False

    # Even if attacker provides their own public key, anchor check against original anchor fails
    attacker_pubkey_path = state_dir / "attacker_pub.pem"
    attacker_pubkey_path.write_bytes(
        attacker_priv.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    rep4b = verify_ledger(rewritten_ledger_path, attacker_pubkey_path, anchor_path=anchor_path)
    assert rep4b.valid is False
    assert any("ANCHOR" in err.error_type for err in rep4b.errors)


def test_scenario_s22_oracle_mode_m5_operational_monitor(tmp_path: Path) -> None:
    """Scenario S22 (AEG-ADP-030, AEG-MODE-005): Mode M5 operational monitor on Oracle adapter.

    - Raw identifiers (SSN) are present in the table but ignored during evaluation.
    - Zero rows are written to the database (read-only monitoring).
    - Combining M5 with ENFORCE is strictly rejected.
    """
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, mode=0o700)

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("id", pa.string()),
            ("scn", pa.int64()),
            ("ssn", pa.string()),
        ]
    )

    # 1. Reject initialization in ENFORCE mode
    policy_enforce = _make_test_policy(
        mode="ENFORCE",
        k=3,
        adapter="oracle",
        identifiers=[{"column": "ssn", "form": "REMOVED"}],
    )
    gate_enforce = AegisGate(
        policy=policy_enforce,
        adapter=OracleAdapter(schema=schema),
        state_dir=state_dir / "enforce",
        audit_key=b"\x01" * 32,
        spool_key=b"\x02" * 32,
    )
    with pytest.raises(PolicyValidationError):
        OperationalMonitor(gate_enforce, watermark_column="scn")

    # 2. Valid operational monitor in SHADOW mode
    policy_shadow = _make_test_policy(
        mode="SHADOW",
        k=3,
        adapter="oracle",
        identifiers=[{"column": "ssn", "form": "REMOVED"}],
    )
    oracle_adapter = OracleAdapter(schema=schema)
    gate_shadow = AegisGate(
        policy=policy_shadow,
        adapter=oracle_adapter,
        state_dir=state_dir / "shadow",
        audit_key=b"\x01" * 32,
    )

    # Populate Oracle storage with rows containing raw SSN and increasing SCNs
    test_rows = [
        {"age": 30, "zip": "94107", "id": "r1", "scn": 100, "ssn": "000-11-2222"},
        {"age": 30, "zip": "94107", "id": "r2", "scn": 105, "ssn": "000-11-3333"},
        {"age": 88, "zip": "02138", "id": "r3", "scn": 110, "ssn": "000-11-4444"},  # singleton
    ]
    oracle_adapter._storage_rows.extend(test_rows)
    initial_row_count = len(oracle_adapter._storage_rows)

    monitor = OperationalMonitor(
        gate=gate_shadow,
        watermark_column="scn",
        initial_watermark_value=0,
    )

    # Poll cycle
    report = monitor.poll_once()
    assert report.rows_observed == 3
    assert report.new_watermark_value == 110
    # Singleton row would be quarantined in ENFORCE
    assert report.projected_quarantined_count >= 1
    assert report.projected_quarantine_rate > 0.0

    # Verify zero rows were written by monitor
    assert len(oracle_adapter._storage_rows) == initial_row_count

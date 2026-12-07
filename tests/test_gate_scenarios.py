"""Named scenario tests for AegisGate orchestration.

Covers AEG-GATE-001, AEG-GATE-002, AEG-GATE-003, AEG-GATE-004,
AEG-MODE-001, AEG-CON-001..005, AEG-API-001..003, AEG-FLT-001, AEG-ENF-002, AEG-ADV-001.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import pyarrow as pa
import pytest
from aegis.adapters.base import CommitResult
from aegis.adapters.memory import MemoryAdapter
from aegis.exceptions import BatchRejectedError, CommitConflictError, PolicyValidationError
from aegis.gate import AegisGate
from aegis.models import BatchVerdict, ReasonCode, RowVerdict
from aegis.policy import Policy


def _load_fixtures() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    fixture_dir = Path(__file__).parent / "fixtures" / "margaret_holden"
    with open(fixture_dir / "baseline.json", encoding="utf-8") as f:
        baseline = json.load(f)
    with open(fixture_dir / "stream.json", encoding="utf-8") as f:
        stream = json.load(f)
    return baseline, stream


def _make_policy_dict(
    *,
    mode: str = "ENFORCE",
    transaction_mode: str = "ROW_LEVEL_SPLIT",
    all_or_nothing_action: str = "QUARANTINE",
    quarantine_mode: str = "AUGMENTED",
    k: int = 5,
    anchors: Optional[list[str]] = None,
    identifiers: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    policy: dict[str, Any] = {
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
            {"column": "hours_per_week", "type": "integer"},
            {"column": "zip", "type": "string", "normalize": {"zero_pad": 5}},
        ],
        "anchors": ["age", "zip"] if anchors is None else anchors,
        "identifiers": [] if identifiers is None else identifiers,
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": transaction_mode,
        "all_or_nothing_action": all_or_nothing_action,
        "quarantine": {
            "mode": quarantine_mode,
            "retention_days": 30,
            "namespace": "patients_quarantine",
        },
    }
    return policy


def _make_batches(
    baseline_data: list[dict[str, Any]], stream_data: list[dict[str, Any]]
) -> tuple[pa.RecordBatch, pa.RecordBatch, pa.Schema]:
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("hours_per_week", pa.int64()),
            ("zip", pa.string()),
            ("id", pa.string()),
        ]
    )
    b_batch = pa.RecordBatch.from_pylist(baseline_data, schema=schema)
    s_batch = pa.RecordBatch.from_pylist(stream_data, schema=schema)
    return b_batch, s_batch, schema


def test_scenario_s1_margaret_holden_augmented(tmp_path: Path) -> None:
    """Scenario S1: Margaret Holden end-to-end on MemoryAdapter with AUGMENTED layout.

    Baseline: 55 rows in 11 classes of 5.
    Stream: 20 rows matching existing classes + Margaret (age 88, hours_per_week 99, zip 02138).
    Result: 20 admitted, Margaret quarantined with BELOW_K.
    """
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = MemoryAdapter(schema=schema, quarantine_mode="AUGMENTED")
    # Pre-seed baseline in storage
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    policy = Policy.load(_make_policy_dict(quarantine_mode="AUGMENTED"))
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "stream_batch_001")

        assert res.verdict == BatchVerdict.PARTIAL
        assert res.total_records == 21
        assert res.admitted_count == 20
        assert res.quarantined_count == 1
        assert res.spooled_count == 0

        # Row verdicts: first 20 admitted, Margaret quarantined with BELOW_K
        assert list(res.row_verdicts[:20]) == ["ADMITTED"] * 20
        assert res.row_verdicts[20] == "QUARANTINED"
        assert res.row_reasons[20] == "BELOW_K"

        # Storage assertions: 55 baseline + 20 stream = 75 in protected table
        assert adapter.current_table is not None
        assert adapter.current_table.num_rows == 75

        # Quarantine table has 1 row (Margaret)
        assert adapter.quarantined_table is not None
        assert adapter.quarantined_table.num_rows == 1
        assert "_aegis_reason" in adapter.quarantined_table.column_names
        assert adapter.quarantined_table["_aegis_reason"].to_pylist() == ["BELOW_K"]


def test_scenario_s1_margaret_holden_json_blob(tmp_path: Path) -> None:
    """Scenario S1: Margaret Holden end-to-end on MemoryAdapter with JSON_BLOB layout.

    Tests JSON blob packing of quarantined record (AEG-QUA-002).
    """
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = MemoryAdapter(schema=schema, quarantine_mode="JSON_BLOB")
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    policy = Policy.load(_make_policy_dict(quarantine_mode="JSON_BLOB"))
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "stream_batch_002")

        assert res.verdict == BatchVerdict.PARTIAL
        assert res.admitted_count == 20
        assert res.quarantined_count == 1

        assert adapter.current_table is not None
        assert adapter.current_table.num_rows == 75

        assert adapter.quarantined_table is not None
        assert adapter.quarantined_table.num_rows == 1
        assert "payload_json" in adapter.quarantined_table.column_names

        payload = json.loads(adapter.quarantined_table["payload_json"].to_pylist()[0])
        assert payload["age"] == 88
        assert payload["hours_per_week"] == 99
        assert payload["zip"] == "02138"
        assert payload["id"] == "margaret"


def test_scenario_s8_all_or_nothing_quarantine(tmp_path: Path) -> None:
    """Scenario S8: ALL_OR_NOTHING with QUARANTINE action (AEG-GATE-004, Section 10.3).

    Batch contains 2 rows of class A (k=2) and 1 row of class B (fails k=2).
    Action QUARANTINE: all rows quarantined, 0 rows admitted to protected table.
    """
    schema = pa.schema(
        [
            ("dept", pa.string()),
            ("id", pa.string()),
        ]
    )
    policy_dict: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "employees", "adapter": "memory"},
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
            "reason": "Test",
        },
        "quasi_identifiers": [{"column": "dept", "type": "string"}],
        "anchors": [],
        "identifiers": [],
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ALL_OR_NOTHING",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "employees_quarantine",
        },
    }

    batch = pa.RecordBatch.from_pylist(
        [
            {"dept": "billing", "id": "1"},
            {"dept": "billing", "id": "2"},
            {"dept": "security", "id": "3"},
        ],
        schema=schema,
    )

    adapter = MemoryAdapter(schema=schema)
    gate = AegisGate(
        Policy.load(policy_dict), adapter, tmp_path / "state", spool_dir=tmp_path / "spool"
    )

    with gate:
        res = gate.admit(batch, "aon_q_batch")

        assert res.verdict == BatchVerdict.QUARANTINED
        assert res.admitted_count == 0
        assert res.quarantined_count == 3
        assert list(res.row_verdicts) == ["QUARANTINED"] * 3

        # Protected table has 0 rows
        assert adapter.current_table is None or adapter.current_table.num_rows == 0
        # Quarantine table has all 3 rows
        assert adapter.quarantined_table is not None
        assert adapter.quarantined_table.num_rows == 3


def test_scenario_s8_all_or_nothing_reject(tmp_path: Path) -> None:
    """Scenario S8: ALL_OR_NOTHING with REJECT action (AEG-GATE-004, Section 10.3).

    Batch contains 1 failing row.
    Action REJECT: raises BatchRejectedError; 0 rows written anywhere.
    """
    schema = pa.schema(
        [
            ("dept", pa.string()),
            ("id", pa.string()),
        ]
    )
    policy_dict: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": "employees", "adapter": "memory"},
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
            "reason": "Test",
        },
        "quasi_identifiers": [{"column": "dept", "type": "string"}],
        "anchors": [],
        "identifiers": [],
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ALL_OR_NOTHING",
        "all_or_nothing_action": "REJECT",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "employees_quarantine",
        },
    }

    batch = pa.RecordBatch.from_pylist(
        [
            {"dept": "billing", "id": "1"},
            {"dept": "billing", "id": "2"},
            {"dept": "security", "id": "3"},
        ],
        schema=schema,
    )

    adapter = MemoryAdapter(schema=schema)
    gate = AegisGate(
        Policy.load(policy_dict), adapter, tmp_path / "state", spool_dir=tmp_path / "spool"
    )

    with gate:
        with pytest.raises(BatchRejectedError) as exc_info:
            gate.admit(batch, "aon_r_batch")

        msg = str(exc_info.value).lower()
        assert "batchrejectederror" in msg or "rejected" in msg
        # Nothing written to storage or quarantine
        assert adapter.current_table is None or adapter.current_table.num_rows == 0
        assert adapter.quarantined_table is None or adapter.quarantined_table.num_rows == 0


def test_scenario_s10_raw_identifier_enforce_rejected() -> None:
    """Scenario S10: Policy declares identifier as RAW with ENFORCE.

    Covers AEG-PII-001..003, Section 10.3.
    Acceptance criterion: PolicyValidationError is raised.
    """
    policy_dict = _make_policy_dict(
        mode="ENFORCE",
        identifiers=[{"column": "ssn", "form": "RAW"}],
    )
    with pytest.raises(PolicyValidationError):
        Policy.load(policy_dict)


def test_scenario_s12_short_circuit_with_fixpoint(tmp_path: Path) -> None:
    """Scenario S12: Short-circuit with fixpoint (AEG-GATE-001, Section 10.3).

    Class of 5 candidate rows (k=5), but 1 row removed by anchor rule (null anchor).
    Remaining 4 rows must be evaluated against history (c_hist=0), NOT admitted by short-circuit.
    """
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("id", pa.string()),
        ]
    )
    policy_dict: dict[str, Any] = {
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
        "k": 5,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Fixpoint test",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
        ],
        "anchors": ["zip"],
        "identifiers": [],
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "patients_quarantine",
        },
    }

    # 4 rows with valid zip, 1 row with null zip
    batch = pa.RecordBatch.from_pylist(
        [
            {"age": 40, "zip": "90210", "id": "1"},
            {"age": 40, "zip": "90210", "id": "2"},
            {"age": 40, "zip": "90210", "id": "3"},
            {"age": 40, "zip": "90210", "id": "4"},
            {"age": 40, "zip": None, "id": "5"},
        ],
        schema=schema,
    )

    adapter = MemoryAdapter(schema=schema)
    gate = AegisGate(
        Policy.load(policy_dict), adapter, tmp_path / "state", spool_dir=tmp_path / "spool"
    )

    with gate:
        res = gate.admit(batch, "fixpoint_batch")

        assert res.verdict == BatchVerdict.QUARANTINED
        assert res.admitted_count == 0
        assert res.quarantined_count == 5

        # Row 4 quarantined with MISSING_ANCHOR
        assert res.row_verdicts[4] == RowVerdict.QUARANTINED
        assert res.row_reasons[4] == ReasonCode.MISSING_ANCHOR

        # Rows 0..3 quarantined with BELOW_K (not short-circuited!)
        for i in range(4):
            assert res.row_verdicts[i] == RowVerdict.QUARANTINED
            assert res.row_reasons[i] == ReasonCode.BELOW_K


def test_shadow_mode_admit_all(tmp_path: Path) -> None:
    """SHADOW mode: decision procedure runs and reports verdicts, but writes all rows.

    Covers AEG-MODE-001.
    """
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = MemoryAdapter(schema=schema)
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    policy = Policy.load(_make_policy_dict(mode="SHADOW"))
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "shadow_stream_batch")

        # Decision procedure produces identical verdicts
        assert res.row_verdicts[20] == "QUARANTINED"
        assert res.row_reasons[20] == "BELOW_K"

        # In SHADOW mode, all 21 stream rows are committed to protected storage
        # 55 baseline + 21 stream = 76 rows in protected table!
        assert adapter.current_table is not None
        assert adapter.current_table.num_rows == 76
        # Quarantine store is untouched (0 rows)
        assert adapter.quarantined_table is None or adapter.quarantined_table.num_rows == 0


def test_commit_metadata_read_back(tmp_path: Path) -> None:
    """Commit metadata carries batch_id, policy_hash, and aegis_version (AEG-ENF-002)."""
    schema = pa.schema(
        [
            ("dept", pa.string()),
            ("id", pa.string()),
        ]
    )
    policy = Policy.load(
        _make_policy_dict(
            k=2,
            anchors=[],
        )
    )
    adapter = MemoryAdapter(schema=schema)
    batch = pa.RecordBatch.from_pylist(
        [
            {"age": 30, "hours_per_week": 40, "zip": "02100", "id": "1"},
            {"age": 30, "hours_per_week": 40, "zip": "02100", "id": "2"},
        ],
        schema=pa.schema(
            [
                ("age", pa.int64()),
                ("hours_per_week", pa.int64()),
                ("zip", pa.string()),
                ("id", pa.string()),
            ]
        ),
    )

    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")
    with gate:
        gate.admit(batch, "test_metadata_batch")

        meta = adapter.get_commit_metadata("test_metadata_batch")
        assert meta["batch_id"] == "test_metadata_batch"
        assert meta["policy_hash"] == policy.policy_hash
        import aegis

        assert meta["aegis_version"] == aegis.__version__


def test_verdict_visibility_and_no_pii_in_logs(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Per-row verdicts returned only to caller; no PII/QI literals in logs or metrics.

    Covers AEG-OBS-003, LLR-LOG-002, AEG-ADV-001.
    """
    import logging

    caplog.set_level(logging.DEBUG, logger="aegis")

    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = MemoryAdapter(schema=schema)
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    policy = Policy.load(_make_policy_dict())
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "vis_batch_001")

        # Per-row verdicts are accessible ONLY on caller's AdmissionResult
        assert len(res.row_verdicts) == 21
        assert res.row_verdicts[20] == "QUARANTINED"

        # Assert no fixture QI / identifier literal appears in any logged record
        forbidden_literals = ["02138", "02100", "02101", "margaret", "Holden"]
        for record in caplog.records:
            msg = record.getMessage()
            for forbidden in forbidden_literals:
                assert forbidden not in msg, f"Leak detected in log message: {msg}"

        # Assert metrics contain only numeric counts, no literals
        metrics = gate.get_metrics()
        for k, v in metrics.items():
            assert isinstance(v, (int, float))
            for forbidden in forbidden_literals:
                assert forbidden not in k, f"Leak detected in metric key: {k}"


class ConflictInjectingAdapter(MemoryAdapter):
    """Adapter that injects a CommitConflictError on the first commit attempt."""

    def __init__(self, schema: pa.Schema) -> None:
        super().__init__(schema=schema)
        self.conflict_injected = False

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        if not self.conflict_injected and batch_id != "baseline_seed":
            self.conflict_injected = True
            # Simulate foreign append advancing watermark
            foreign_batch = pa.RecordBatch.from_pylist(
                [{"age": 20, "hours_per_week": 40, "zip": "02100", "id": "foreign_1"}],
                schema=self._schema,
            )
            super().commit(
                admitted=foreign_batch,
                quarantined=None,
                batch_id="foreign_commit",
                expected_watermark=expected_watermark,
                metadata={},
            )
            raise CommitConflictError("Simulated concurrent commit conflict")
        return super().commit(
            admitted, quarantined, batch_id, expected_watermark, metadata, released_row_ids
        )


def test_commit_conflict_hydration_and_retry(tmp_path: Path) -> None:
    """Conflict retry: hydrations replay changes and commit succeeds on retry.

    Covers AEG-CON-001, AEG-CON-004.
    """
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = ConflictInjectingAdapter(schema=schema)
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    policy = Policy.load(_make_policy_dict())
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "retry_stream_batch")

        # Succeeded after conflict and hydration!
        assert adapter.conflict_injected is True
        assert res.verdict == BatchVerdict.PARTIAL
        assert res.admitted_count == 20
        assert res.quarantined_count == 1


class FaultInjectingAdapter(MemoryAdapter):
    """Adapter that simulates unexpected storage failure during commit."""

    def commit(
        self,
        admitted: Optional[pa.RecordBatch],
        quarantined: Optional[pa.RecordBatch],
        batch_id: str,
        expected_watermark: str,
        metadata: Mapping[str, str],
        released_row_ids: Optional[Sequence[str]] = None,
    ) -> CommitResult:
        if batch_id != "baseline_seed":
            raise OSError("Simulated storage drive failure")
        return super().commit(
            admitted, quarantined, batch_id, expected_watermark, metadata, released_row_ids
        )


def test_storage_error_fault_spooling(tmp_path: Path) -> None:
    """Storage error during commit spools batch with ENGINE_FAULT (LLR-ORC-001, AEG-FLT-001)."""
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = FaultInjectingAdapter(schema=schema)
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    spool_dir = tmp_path / "spool"
    policy = Policy.load(_make_policy_dict())
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=spool_dir)

    with gate:
        res = gate.admit(s_batch, "fault_batch_001")

        assert res.verdict == BatchVerdict.SPOOLED
        assert res.admitted_count == 0
        assert res.spooled_count == 21
        assert list(res.row_verdicts) == ["SPOOLED"] * 21
        assert list(res.row_reasons) == ["ENGINE_FAULT"] * 21

        # Check spool file created
        table_spool_dir = spool_dir / "patients"
        assert table_spool_dir.exists()
        spool_files = list(table_spool_dir.glob("*.aegisspool"))
        assert len(spool_files) >= 1

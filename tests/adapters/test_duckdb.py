"""Conformance and unit tests for DuckDBAdapter (AEG-ADP-011, Section 10.3).

Covers LLR-DDB-001..009, AEG-SPA-001, -009, AEG-QUA-001, -002, AEG-ENF-001,
Scenarios S1, S13, S14, and Morton clustered writes knockout ratio comparison.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Mapping, Optional, Sequence

import numpy as np
import pyarrow as pa
import pytest
from aegis._core import Engine
from aegis.adapters.base import (
    Capabilities,
    CommitResult,
    EnforcementReport,
    QuarantineFilter,
    StorageAdapter,
)
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.exceptions import (
    EnforcementPointError,
    EnforcementPointWarning,
)
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy

from tests.adapters.conformance import AdapterConformanceSuite
from tests.test_gate_scenarios import _load_fixtures, _make_batches, _make_policy_dict


class TestDuckDBAdapterConformance(AdapterConformanceSuite):
    """DuckDBAdapter instantiation of the shared adapter conformance suite."""

    def create_adapter(
        self,
        schema: pa.Schema,
        *,
        quarantine_mode: str = "AUGMENTED",
    ) -> StorageAdapter:
        adapter = DuckDBAdapter(
            ":memory:",
            "patients",
            initial_schema=schema,
            quarantine_mode=quarantine_mode,
        )
        adapter.prepare()
        return adapter


def test_duckdb_adapter_context_manager(test_schema: pa.Schema) -> None:
    with DuckDBAdapter(":memory:", "patients", initial_schema=test_schema) as adapter:
        adapter.prepare()
        assert adapter.current_watermark() == "0"


def test_duckdb_adapter_sample(test_schema: pa.Schema) -> None:
    adapter = DuckDBAdapter(":memory:", "patients", initial_schema=test_schema)
    adapter.prepare()
    batch = pa.RecordBatch.from_arrays(
        [
            pa.array(list(range(20)), type=pa.int64()),
            pa.array([f"021{i:02d}" for i in range(20)], type=pa.string()),
            pa.array([float(i) for i in range(20)], type=pa.float64()),
        ],
        schema=test_schema,
    )
    adapter.commit(
        admitted=batch,
        quarantined=None,
        batch_id="b-sample",
        expected_watermark="0",
        metadata={},
    )

    s1 = adapter.sample(rows=5, seed=42)
    s2 = adapter.sample(rows=5, seed=42)
    assert s1.num_rows == 5
    assert s1.equals(s2)  # Deterministic seed


def test_duckdb_adapter_delete(test_schema: pa.Schema) -> None:
    adapter = DuckDBAdapter(":memory:", "patients", initial_schema=test_schema)
    adapter.prepare()
    batch = pa.RecordBatch.from_arrays(
        [
            pa.array([1, 2, 3], type=pa.int64()),
            pa.array(["a", "b", "c"], type=pa.string()),
            pa.array([1.0, 2.0, 3.0], type=pa.float64()),
        ],
        schema=test_schema,
    )
    res1 = adapter.commit(
        admitted=batch,
        quarantined=None,
        batch_id="b-init",
        expected_watermark="0",
        metadata={},
    )

    to_delete = pa.Table.from_batches([batch.slice(0, 1)])
    res2 = adapter.delete(to_delete, batch_id="b-del")
    assert res2.new_watermark != res1.new_watermark


def test_duckdb_enforcement_report() -> None:
    """LLR-DDB-009: check_enforcement reports scope = 'embedded' and never fails."""
    adapter = DuckDBAdapter(":memory:", "patients")
    report = adapter.check_enforcement()
    assert report.scope == "embedded"
    assert report.foreign_writers_detected is False
    assert report.details is not None
    assert report.details.get("engine") == "duckdb"


def test_scenario_s1_duckdb_augmented(tmp_path: Path) -> None:
    """Scenario S1: Margaret Holden end-to-end on DuckDBAdapter with AUGMENTED layout."""
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = DuckDBAdapter(
        ":memory:",
        "patients",
        initial_schema=schema,
        quarantine_mode="AUGMENTED",
    )
    adapter.prepare()
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    p_dict = _make_policy_dict(quarantine_mode="AUGMENTED")
    p_dict["table"]["adapter"] = "duckdb"
    policy = Policy.load(p_dict)
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "stream_batch_001")

        assert res.verdict == BatchVerdict.PARTIAL
        assert res.total_records == 21
        assert res.admitted_count == 20
        assert res.quarantined_count == 1
        assert res.spooled_count == 0

        assert list(res.row_verdicts[:20]) == ["ADMITTED"] * 20
        assert res.row_verdicts[20] == "QUARANTINED"
        assert res.row_reasons[20] == "BELOW_K"

        # Check protected table row count via sample
        full_tbl = adapter.sample(rows=1000, seed=1)
        assert full_tbl.num_rows == 75

        # Check quarantine table
        assert gate.engine is not None
        q_tbl = adapter.read_quarantined(QuarantineFilter(policy_hash=gate.engine.policy_hash()))
        assert q_tbl.num_rows == 1
        assert q_tbl["_aegis_reason"][0].as_py() == "BELOW_K"
        assert q_tbl["age"][0].as_py() == 88


def test_scenario_s1_duckdb_json_blob(tmp_path: Path) -> None:
    """Scenario S1: Margaret Holden end-to-end on DuckDBAdapter with JSON_BLOB layout."""
    baseline_data, stream_data = _load_fixtures()
    b_batch, s_batch, schema = _make_batches(baseline_data, stream_data)

    adapter = DuckDBAdapter(
        ":memory:",
        "patients",
        initial_schema=schema,
        quarantine_mode="JSON_BLOB",
    )
    adapter.prepare()
    adapter.commit(
        admitted=b_batch,
        quarantined=None,
        batch_id="baseline_seed",
        expected_watermark="0",
        metadata={},
    )

    p_dict = _make_policy_dict(quarantine_mode="JSON_BLOB")
    p_dict["table"]["adapter"] = "duckdb"
    policy = Policy.load(p_dict)
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")

    with gate:
        res = gate.admit(s_batch, "stream_batch_001")

        assert res.verdict == BatchVerdict.PARTIAL
        assert res.admitted_count == 20
        assert res.quarantined_count == 1
        assert gate.engine is not None
        q_tbl = adapter.read_quarantined(QuarantineFilter(policy_hash=gate.engine.policy_hash()))
        assert q_tbl.num_rows == 1
        assert "payload_json" in q_tbl.column_names
        payload = json.loads(q_tbl["payload_json"][0].as_py())
        assert payload["age"] == 88
        assert payload["hours_per_week"] == 99
        assert payload["zip"] == "02138"


def test_scenarios_s13_and_s14_stage1_void(tmp_path: Path) -> None:
    """Scenarios S13 and S14 on DuckDB:

    S13: Candidate outside row-group boxes -> quarantined without Stage 2 lookup.
    S14: Candidate outside row-group boxes with candidate count >= k -> admitted by short-circuit.
    """
    schema = pa.schema([("age", pa.int64()), ("hours_per_week", pa.int64()), ("zip", pa.string())])
    adapter = DuckDBAdapter(":memory:", "patients", initial_schema=schema)
    adapter.prepare()

    # Seed baseline in range age 20..30, hours 35..45
    base_batch = pa.RecordBatch.from_arrays(
        [
            pa.array([20, 25, 30] * 5, type=pa.int64()),
            pa.array([35, 40, 45] * 5, type=pa.int64()),
            pa.array(["02138"] * 15, type=pa.string()),
        ],
        schema=schema,
    )
    adapter.commit(
        admitted=base_batch,
        quarantined=None,
        batch_id="b-base",
        expected_watermark="0",
        metadata={},
    )

    p_dict = _make_policy_dict(k=5)
    p_dict["table"]["adapter"] = "duckdb"
    p_dict["operational_columns"] = []
    p_dict["stage1"] = {"enabled": True, "cliques": [["age", "hours_per_week"]]}
    policy = Policy.load(p_dict)

    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")
    with gate:
        # S13: Single candidate outside baseline bounds: (age=80, hours=80), count=1 < k=5
        batch_s13 = pa.RecordBatch.from_arrays(
            [pa.array([80]), pa.array([80]), pa.array(["02138"])],
            schema=schema,
        )
        res_s13 = gate.admit(batch_s13, "batch_s13")
        assert res_s13.verdict == BatchVerdict.QUARANTINED
        assert res_s13.quarantined_count == 1
        assert res_s13.row_verdicts[0] == "QUARANTINED"
        assert res_s13.row_reasons[0] == "BELOW_K"

        # S14: Candidate outside baseline bounds with count = 5 >= k=5
        batch_s14 = pa.RecordBatch.from_arrays(
            [pa.array([85] * 5), pa.array([85] * 5), pa.array(["02138"] * 5)],
            schema=schema,
        )
        res_s14 = gate.admit(batch_s14, "batch_s14")
        assert res_s14.verdict == BatchVerdict.APPROVED
        assert res_s14.admitted_count == 5
        assert list(res_s14.row_verdicts) == ["ADMITTED"] * 5
        assert list(res_s14.row_reasons) == ["NONE"] * 5


def test_clustered_writes_knockout_comparison() -> None:
    """AEG-SPA-009: Test knockout ratio with clustering is higher than without."""
    schema = pa.schema([("age", pa.int64()), ("score", pa.float64())])
    p_dict = {
        "policy_version": "1.0.0",
        "status": "approved",
        "table": {"adapter": "duckdb", "name": "clustered_test"},
        "mode": "ENFORCE",
        "enforcement": {
            "approved_by": "auditor@example.com",
            "approved_at": "2026-10-15T12:00:00Z",
            "strict_enforcement": True,
        },
        "integration_mode": "SDK",
        "k": 2,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "auditor@example.com",
            "attested_at": "2026-10-15T12:00:00Z",
            "reason": "Clustered writes test",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "score", "type": "float"},
        ],
        "anchors": ["age"],
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "stage1": {
            "enabled": True,
            "cliques": [["age", "score"]],
        },
    }
    engine = Engine(json.dumps(p_dict), audit_key=None, spool_key=None, spool_key_id=None)

    # Generate 245,760 points spanning 2 distinct clusters (exactly 2 DuckDB row groups of 122,880)
    n_points = 245760
    rng = np.random.default_rng(42)
    ages = np.empty(n_points, dtype=np.int64)
    scores = np.empty(n_points, dtype=np.float64)

    # Interleaved points between Cluster A [10, 20] and Cluster B [80, 90]
    ages[0::2] = rng.integers(10, 20, size=n_points // 2)
    scores[0::2] = rng.uniform(1.0, 2.0, size=n_points // 2)
    ages[1::2] = rng.integers(80, 90, size=n_points // 2)
    scores[1::2] = rng.uniform(8.0, 9.0, size=n_points // 2)

    batch = pa.RecordBatch.from_arrays([pa.array(ages), pa.array(scores)], schema=schema)

    # 1. Unclustered adapter (cluster_writes=False)
    adp_uncl = DuckDBAdapter(
        ":memory:",
        "uncl_test",
        initial_schema=schema,
        cluster_writes=False,
        engine=engine,
    )
    adp_uncl.prepare()
    adp_uncl.commit(batch, None, "b1", "0", {})
    bounds_uncl = adp_uncl.stage1_bounds(["age", "score"])

    # 2. Clustered adapter (cluster_writes=True)
    adp_cl = DuckDBAdapter(
        ":memory:",
        "cl_test",
        initial_schema=schema,
        cluster_writes=True,
        engine=engine,
    )
    adp_cl.prepare()
    adp_cl.commit(batch, None, "b1", "0", {})
    bounds_cl = adp_cl.stage1_bounds(["age", "score"])

    # Probes in the spatial void between clusters (age in 45..55, score=5.0)
    probe_ages = list(range(45, 55))
    probe_scores = [5.0] * 10
    probe_batch = pa.RecordBatch.from_arrays(
        [pa.array(probe_ages, type=pa.int64()), pa.array(probe_scores, type=pa.float64())],
        schema=schema,
    )

    # Knockout on unclustered bounds: row groups cover [10, 89], so probes intersect bounds
    engine.set_stage1_bounds(bounds_uncl.watermark, bounds_uncl.table, bounds_uncl.coverage_ok)
    plan_uncl = engine.evaluate(probe_batch, "probe_uncl", batch_id_column=False)
    knockouts_uncl = plan_uncl.stage_stats["stage1_void"]

    # Knockout on clustered bounds: row groups cover tight intervals, void is proved
    engine.set_stage1_bounds(bounds_cl.watermark, bounds_cl.table, bounds_cl.coverage_ok)
    plan_cl = engine.evaluate(probe_batch, "probe_cl", batch_id_column=False)
    knockouts_cl = plan_cl.stage_stats["stage1_void"]

    # Clustered knockout count must be strictly higher than unclustered
    assert knockouts_cl > knockouts_uncl
    assert knockouts_cl == 10  # 100% of spatial void queries knocked out by Stage 1
    assert knockouts_uncl == 0  # 0% knocked out by Stage 1 on unclustered bounds


def test_gate_refuses_enforce_on_foreign_writers(tmp_path: Path) -> None:
    """AEG-ENF-001: Gate refuses ENFORCE with strict_enforcement when foreign writers exist."""

    class ForeignWriterStubAdapter(StorageAdapter):
        def connect(self) -> None:
            pass

        def close(self) -> None:
            pass

        def capabilities(self) -> Capabilities:
            return Capabilities(
                atomic_multi_table=True,
                change_feed=False,
                stage1_bounds=False,
                deletes=False,
                permission_check=True,
                row_counts=False,
                batch_id_column=True,
            )

        def describe_schema(self) -> pa.Schema:
            return pa.schema([("age", pa.int64())])

        def sample(self, rows: int, seed: int) -> pa.Table:
            return pa.Table.from_batches([], schema=self.describe_schema())

        def open_snapshot(self, columns: Sequence[str]) -> tuple[str, pa.RecordBatchReader]:
            return "0", pa.RecordBatchReader.from_batches(self.describe_schema(), [])

        def current_watermark(self) -> str:
            return "0"

        def commit(
            self,
            admitted: Optional[pa.RecordBatch],
            quarantined: Optional[pa.RecordBatch],
            batch_id: str,
            expected_watermark: str,
            metadata: Mapping[str, str],
            released_row_ids: Optional[Sequence[str]] = None,
        ) -> CommitResult:
            return CommitResult("1", 0, 0, 0, False)

        def read_quarantined(self, flt: QuarantineFilter) -> pa.Table:
            return pa.Table.from_batches([], schema=self.describe_schema())

        def check_enforcement(self) -> EnforcementReport:
            return EnforcementReport(
                scope="external",
                foreign_writers_detected=True,
                details={"grantee": "rogue_writer"},
            )

    stub = ForeignWriterStubAdapter()

    # 1. With strict_enforcement = True: Gate refuses to start and raises EnforcementPointError
    p_strict = _make_policy_dict(mode="ENFORCE")
    p_strict["enforcement"]["strict_enforcement"] = True
    gate_strict = AegisGate(
        Policy.load(p_strict), stub, tmp_path / "st1", spool_dir=tmp_path / "sp1"
    )

    with pytest.raises(EnforcementPointError, match="Foreign writers detected"):
        gate_strict.open()

    # 2. With strict_enforcement = False: Gate emits EnforcementPointWarning and starts
    p_lenient = _make_policy_dict(mode="ENFORCE")
    p_lenient["enforcement"]["strict_enforcement"] = False
    gate_lenient = AegisGate(
        Policy.load(p_lenient), stub, tmp_path / "st2", spool_dir=tmp_path / "sp2"
    )

    with pytest.warns(EnforcementPointWarning, match="Foreign writers detected"):
        gate_lenient.open()
    gate_lenient.close()

"""Shared storage adapter conformance suite per Section 10.1 (LLR-ADP-004)."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Optional, Sequence

import pyarrow as pa
import pytest
from aegis.adapters.base import QuarantineFilter, StorageAdapter
from aegis.exceptions import CapabilityNotSupportedError, CommitConflictError


class AdapterConformanceSuite(ABC):
    """Parametrized conformance suite for Aegis storage adapters."""

    @abstractmethod
    def create_adapter(
        self,
        schema: pa.Schema,
        *,
        quarantine_mode: str = "AUGMENTED",
    ) -> StorageAdapter:
        """Create a fresh adapter instance for testing."""

    def make_admitted_batch(
        self,
        schema: pa.Schema,
        ages: Sequence[int] = (25, 30),
        zips: Optional[Sequence[str]] = None,
        scores: Optional[Sequence[float]] = None,
    ) -> pa.RecordBatch:
        n = len(ages)
        if zips is None:
            zips = [f"021{i:02d}" for i in range(n)]
        if scores is None:
            scores = [float(i) for i in range(n)]
        return pa.RecordBatch.from_arrays(
            [
                pa.array(ages, type=pa.int64()),
                pa.array(zips, type=pa.string()),
                pa.array(scores, type=pa.float64()),
            ],
            schema=schema,
        )

    def make_quarantined_batch(
        self,
        schema: pa.Schema,
        batch_id: str = "b-q",
        policy_hash: str = "hash123",
        row_id: str = "b-q:0",
        class_id: str = "cid-001",
    ) -> pa.RecordBatch:
        # Protected table columns
        cols: list[pa.Array] = [
            pa.array([88], type=pa.int64()),
            pa.array(["99999"], type=pa.string()),
            pa.array([3.5], type=pa.float64()),
        ]
        fields = list(schema)

        # Audit columns
        now_dt = datetime.now(timezone.utc)
        audit_fields = [
            pa.field("_aegis_row_id", pa.string(), False),
            pa.field("_aegis_batch_id", pa.string(), False),
            pa.field("_aegis_policy_hash", pa.string(), False),
            pa.field("_aegis_reason", pa.string(), False),
            pa.field("_aegis_quarantined_at", pa.timestamp("us", tz="UTC"), False),
            pa.field("_aegis_class_id", pa.string(), False),
            pa.field("_aegis_state", pa.string(), False),
            pa.field("_aegis_released_at", pa.timestamp("us", tz="UTC"), True),
            pa.field("_aegis_release_batch_id", pa.string(), True),
        ]
        audit_cols = [
            pa.array([row_id], type=pa.string()),
            pa.array([batch_id], type=pa.string()),
            pa.array([policy_hash], type=pa.string()),
            pa.array(["BELOW_K"], type=pa.string()),
            pa.array([now_dt], type=pa.timestamp("us", tz="UTC")),
            pa.array([class_id], type=pa.string()),
            pa.array(["QUARANTINED"], type=pa.string()),
            pa.array([None], type=pa.timestamp("us", tz="UTC")),
            pa.array([None], type=pa.string()),
        ]

        fields.extend(audit_fields)
        cols.extend(audit_cols)
        return pa.RecordBatch.from_arrays(cols, schema=pa.schema(fields))

    def test_capabilities(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        caps = adapter.capabilities()
        assert isinstance(caps.atomic_multi_table, bool)
        assert isinstance(caps.change_feed, bool)
        assert isinstance(caps.stage1_bounds, bool)
        assert isinstance(caps.deletes, bool)

    def test_describe_schema(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        sch = adapter.describe_schema()
        assert sch.names[:3] == ["age", "zip", "score"]

    def test_empty_commit(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        wm0 = adapter.current_watermark()
        res = adapter.commit(
            admitted=None,
            quarantined=None,
            batch_id="b-empty",
            expected_watermark=wm0,
            metadata={"source": "test"},
        )
        assert res.admitted_rows == 0
        assert res.quarantined_rows == 0
        assert res.already_committed is False
        assert res.new_watermark != wm0

    def test_idempotent_commit(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        wm0 = adapter.current_watermark()
        batch = self.make_admitted_batch(test_schema)

        res1 = adapter.commit(
            admitted=batch,
            quarantined=None,
            batch_id="b-idem",
            expected_watermark=wm0,
            metadata={"m": "1"},
        )
        assert res1.already_committed is False
        assert res1.admitted_rows == 2
        wm1 = res1.new_watermark

        # Re-commit with identical batch_id
        res2 = adapter.commit(
            admitted=batch,
            quarantined=None,
            batch_id="b-idem",
            expected_watermark=wm1,
            metadata={"m": "2"},
        )
        assert res2.already_committed is True
        assert res2.admitted_rows == 0
        assert res2.new_watermark == wm1

        # Check snapshot row count
        _, reader = adapter.open_snapshot(["age"])
        tbl = reader.read_all()
        assert tbl.num_rows == 2  # Not duplicated

    def test_commit_conflict(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        batch = self.make_admitted_batch(test_schema)

        with pytest.raises(CommitConflictError):
            adapter.commit(
                admitted=batch,
                quarantined=None,
                batch_id="b-conflict",
                expected_watermark="incorrect_watermark_999",
                metadata={},
            )

    def test_snapshot_consistency(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        wm0 = adapter.current_watermark()
        batch1 = self.make_admitted_batch(test_schema, ages=[20, 21])
        res1 = adapter.commit(
            admitted=batch1,
            quarantined=None,
            batch_id="b-snap-1",
            expected_watermark=wm0,
            metadata={},
        )

        # Open snapshot at watermark 1
        snap_wm, reader = adapter.open_snapshot(["age", "zip"])
        assert snap_wm == res1.new_watermark

        # Commit second batch advancing watermark
        batch2 = self.make_admitted_batch(test_schema, ages=[30, 31, 32])
        adapter.commit(
            admitted=batch2,
            quarantined=None,
            batch_id="b-snap-2",
            expected_watermark=res1.new_watermark,
            metadata={},
        )

        # Reader must read the snapshot version, not the newly committed rows
        tbl = reader.read_all()
        assert tbl.num_rows == 2

    def test_change_feed_completeness(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        if not adapter.capabilities().change_feed:
            pytest.skip("change_feed not supported")

        wm0 = adapter.current_watermark()
        batch1 = self.make_admitted_batch(test_schema, ages=[20, 21])
        res1 = adapter.commit(
            admitted=batch1,
            quarantined=None,
            batch_id="b-feed-1",
            expected_watermark=wm0,
            metadata={},
        )

        batch2 = self.make_admitted_batch(test_schema, ages=[30, 31, 32])
        res2 = adapter.commit(
            admitted=batch2,
            quarantined=None,
            batch_id="b-feed-2",
            expected_watermark=res1.new_watermark,
            metadata={},
        )

        changes = list(adapter.stream_changes(since=wm0, columns=["age"]))
        assert len(changes) == 2
        assert changes[0].watermark == res1.new_watermark
        assert changes[1].watermark == res2.new_watermark

        changes_since_1 = list(adapter.stream_changes(since=res1.new_watermark, columns=["age"]))
        assert len(changes_since_1) == 1
        assert changes_since_1[0].watermark == res2.new_watermark

    def test_quarantine_roundtrip_augmented(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema, quarantine_mode="AUGMENTED")
        wm0 = adapter.current_watermark()
        q_batch = self.make_quarantined_batch(
            test_schema, batch_id="bq-1", policy_hash="p-hash-1", row_id="r-1"
        )

        res = adapter.commit(
            admitted=None,
            quarantined=q_batch,
            batch_id="bq-1",
            expected_watermark=wm0,
            metadata={},
        )
        assert res.quarantined_rows == 1

        tbl = adapter.read_quarantined(QuarantineFilter(policy_hash="p-hash-1"))
        assert tbl.num_rows == 1
        assert "_aegis_row_id" in tbl.column_names
        assert tbl["_aegis_row_id"][0].as_py() == "r-1"
        assert tbl["_aegis_state"][0].as_py() == "QUARANTINED"

    def test_quarantine_roundtrip_json_blob(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema, quarantine_mode="JSON_BLOB")
        wm0 = adapter.current_watermark()
        q_batch = self.make_quarantined_batch(
            test_schema, batch_id="bq-blob", policy_hash="p-hash-blob", row_id="r-blob"
        )

        adapter.commit(
            admitted=None,
            quarantined=q_batch,
            batch_id="bq-blob",
            expected_watermark=wm0,
            metadata={},
        )

        tbl = adapter.read_quarantined(QuarantineFilter(policy_hash="p-hash-blob"))
        assert tbl.num_rows == 1
        assert "payload_json" in tbl.column_names
        payload = json.loads(tbl["payload_json"][0].as_py())
        assert payload["age"] == 88
        assert payload["zip"] == "99999"

    def test_release_marking(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema, quarantine_mode="AUGMENTED")
        wm0 = adapter.current_watermark()
        q_batch = self.make_quarantined_batch(
            test_schema, batch_id="bq-rel", policy_hash="p-hash-rel", row_id="r-rel-1"
        )

        res1 = adapter.commit(
            admitted=None,
            quarantined=q_batch,
            batch_id="bq-rel",
            expected_watermark=wm0,
            metadata={},
        )

        # Check before release
        tbl_before = adapter.read_quarantined(
            QuarantineFilter(policy_hash="p-hash-rel", state="QUARANTINED")
        )
        assert tbl_before.num_rows == 1

        # Commit release
        res2 = adapter.commit(
            admitted=None,
            quarantined=None,
            batch_id="b-release-commit",
            expected_watermark=res1.new_watermark,
            metadata={},
            released_row_ids=["r-rel-1"],
        )
        assert res2.released_rows == 1

        # Check after release: no longer QUARANTINED
        tbl_q = adapter.read_quarantined(
            QuarantineFilter(policy_hash="p-hash-rel", state="QUARANTINED")
        )
        assert tbl_q.num_rows == 0

        # Found in RELEASED state
        tbl_r = adapter.read_quarantined(
            QuarantineFilter(policy_hash="p-hash-rel", state="RELEASED")
        )
        assert tbl_r.num_rows == 1
        assert tbl_r["_aegis_release_batch_id"][0].as_py() == "b-release-commit"
        assert tbl_r["_aegis_released_at"][0].as_py() is not None

    def test_bounds_coverage(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        if not adapter.capabilities().stage1_bounds:
            pytest.skip("stage1_bounds not supported")

        wm0 = adapter.current_watermark()
        batch = self.make_admitted_batch(test_schema, ages=[10, 50], scores=[1.0, 5.0])
        adapter.commit(
            admitted=batch,
            quarantined=None,
            batch_id="b-bounds",
            expected_watermark=wm0,
            metadata={},
        )

        bounds = adapter.stage1_bounds(["age", "score"])
        assert bounds.coverage_ok is True
        assert "unit_id" in bounds.table.column_names
        assert "row_count" in bounds.table.column_names
        for col in ["age", "score"]:
            assert f"{col}__min" in bounds.table.column_names
            assert f"{col}__max" in bounds.table.column_names
        assert bounds.table.num_rows >= 1

    def test_capability_errors(self, test_schema: pa.Schema) -> None:
        adapter = self.create_adapter(test_schema)
        if not adapter.capabilities().permission_check:
            with pytest.raises(CapabilityNotSupportedError):
                adapter.check_enforcement()

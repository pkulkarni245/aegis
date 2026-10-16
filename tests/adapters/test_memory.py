"""Conformance and unit tests for MemoryAdapter (AEG-ADP-001, AEG-ADP-002, AEG-ADP-010)."""

from __future__ import annotations

import pyarrow as pa
from aegis.adapters.base import StorageAdapter
from aegis.adapters.memory import MemoryAdapter

from tests.adapters.conformance import AdapterConformanceSuite


class TestMemoryAdapterConformance(AdapterConformanceSuite):
    """MemoryAdapter conformance suite (AEG-ADP-001, AEG-ADP-002, AEG-ADP-010)."""

    def create_adapter(
        self,
        schema: pa.Schema,
        *,
        quarantine_mode: str = "AUGMENTED",
    ) -> StorageAdapter:
        return MemoryAdapter(schema=schema, quarantine_mode=quarantine_mode)


def test_memory_adapter_context_manager(test_schema: pa.Schema) -> None:
    with MemoryAdapter(test_schema) as adapter:
        assert adapter.current_watermark() == "0"


def test_memory_adapter_sample(test_schema: pa.Schema) -> None:
    adapter = MemoryAdapter(test_schema)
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


def test_memory_adapter_delete(test_schema: pa.Schema) -> None:
    adapter = MemoryAdapter(test_schema)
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

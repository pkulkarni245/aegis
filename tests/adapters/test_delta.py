"""Conformance and unit tests for DeltaAdapter (AEG-ADP-020, AEG-ENF-003)."""

from __future__ import annotations

import os
import shutil
import tempfile
from typing import Generator

import pyarrow as pa
import pytest
from aegis.adapters.base import StorageAdapter
from aegis.adapters.delta import DeltaAdapter
from deltalake import write_deltalake

from tests.adapters.conformance import AdapterConformanceSuite


@pytest.fixture
def temp_delta_dirs() -> Generator[tuple[str, str], None, None]:
    tmpdir = tempfile.mkdtemp(prefix="aegis_delta_test_")
    table_uri = os.path.join(tmpdir, "protected_table")
    quarantine_uri = os.path.join(tmpdir, "quarantine_table")
    try:
        yield table_uri, quarantine_uri
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


class TestDeltaAdapterConformance(AdapterConformanceSuite):
    """DeltaAdapter conformance suite (AEG-ADP-020)."""

    def create_adapter(
        self,
        schema: pa.Schema,
        *,
        quarantine_mode: str = "AUGMENTED",
    ) -> StorageAdapter:
        # Create unique temp directories for each test
        tmpdir = tempfile.mkdtemp(prefix="aegis_delta_conf_")
        table_uri = os.path.join(tmpdir, "protected")
        quarantine_uri = os.path.join(tmpdir, "quarantine")
        adapter = DeltaAdapter(
            table_uri=table_uri,
            quarantine_uri=quarantine_uri,
            schema=schema,
            quarantine_mode=quarantine_mode,
        )
        adapter.connect()
        return adapter


def test_delta_adapter_context_manager(
    test_schema: pa.Schema, temp_delta_dirs: tuple[str, str]
) -> None:
    table_uri, quarantine_uri = temp_delta_dirs
    with DeltaAdapter(table_uri, quarantine_uri, schema=test_schema) as adapter:
        assert adapter.current_watermark() == "0"


def test_delta_adapter_sample(test_schema: pa.Schema, temp_delta_dirs: tuple[str, str]) -> None:
    table_uri, quarantine_uri = temp_delta_dirs
    adapter = DeltaAdapter(table_uri, quarantine_uri, schema=test_schema)
    adapter.connect()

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


def test_delta_adapter_delete(test_schema: pa.Schema, temp_delta_dirs: tuple[str, str]) -> None:
    table_uri, quarantine_uri = temp_delta_dirs
    adapter = DeltaAdapter(table_uri, quarantine_uri, schema=test_schema)
    adapter.connect()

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

    _, reader = adapter.open_snapshot(["age"])
    remaining = reader.read_all()
    assert remaining.num_rows == 2
    assert 1 not in remaining["age"].to_pylist()


def test_delta_foreign_write_detection_aeg_enf_003(
    test_schema: pa.Schema, temp_delta_dirs: tuple[str, str]
) -> None:
    """Foreign writes without Aegis metadata are flagged as foreign=True (AEG-ENF-003, S19)."""
    table_uri, quarantine_uri = temp_delta_dirs
    adapter = DeltaAdapter(table_uri, quarantine_uri, schema=test_schema)
    adapter.connect()

    # Initial Aegis commit
    batch1 = pa.RecordBatch.from_arrays(
        [
            pa.array([25], type=pa.int64()),
            pa.array(["02138"], type=pa.string()),
            pa.array([4.2], type=pa.float64()),
        ],
        schema=test_schema,
    )
    res1 = adapter.commit(
        admitted=batch1,
        quarantined=None,
        batch_id="b-aegis-1",
        expected_watermark="0",
        metadata={},
    )
    wm1 = res1.new_watermark

    # Bypass writer performs a direct raw write to the Delta table without Aegis metadata
    foreign_data = pa.table(
        {
            "age": [45, 50],
            "zip": ["90210", "10001"],
            "score": [9.1, 8.5],
        }
    )
    write_deltalake(table_uri, foreign_data, mode="append")

    # Adapter streams changes since wm1
    changes = list(adapter.stream_changes(since=wm1, columns=["age", "zip"]))
    assert len(changes) == 1
    assert changes[0].foreign is True
    assert changes[0].inserted is not None
    assert changes[0].inserted.num_rows == 2
    assert set(changes[0].inserted["age"].to_pylist()) == {45, 50}

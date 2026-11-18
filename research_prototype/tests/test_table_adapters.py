"""
Unit tests for format-agnostic table adapters.
Tests real Delta Lake commit interception and Iceberg manifest tracking.
"""

import os
import shutil
import tempfile
import pytest
import pyarrow as pa
from deltalake import DeltaTable

from app.table_adapters import DeltaLakeFormatAdapter, IcebergFormatAdapter


def test_deltalake_adapter_commit_and_drift_block():
    temp_dir = tempfile.mkdtemp(prefix="delta_privacy_test_")
    qi_cols = ["age", "zip"]

    try:
        adapter = DeltaLakeFormatAdapter(table_uri=temp_dir, qi_columns=qi_cols, k_threshold=5)

        # 1. baseline load: 10 copies of (30, 90210) -> safe
        baseline_data = pa.Table.from_pylist([
            {"age": 30, "zip": "90210", "salary": 70000} for _ in range(10)
        ])
        success, res = adapter.append_data(baseline_data, enforce_privacy=True)
        assert success is True
        assert res.is_compliant is True

        dt = DeltaTable(temp_dir)
        assert dt.version() == 0

        # 2. compliant append: 2 copies of (30, 90210) joining safe cluster
        safe_append = pa.Table.from_pylist([
            {"age": 30, "zip": "90210", "salary": 75000},
            {"age": 30, "zip": "90210", "salary": 80000}
        ])
        success, res = adapter.append_data(safe_append, enforce_privacy=True)
        assert success is True
        assert res.is_compliant is True

        dt = DeltaTable(temp_dir)
        assert dt.version() == 1

        # 3. drift violation: 1 copy of novel outlier (age 99, zip 00000)
        outlier_append = pa.Table.from_pylist([
            {"age": 99, "zip": "00000", "salary": 120000}
        ])
        success, res = adapter.append_data(outlier_append, enforce_privacy=True)
        assert success is False
        assert res.is_compliant is False
        assert res.void_gap_breaches == 1

        # verify delta table was NOT modified (still at version 1)
        dt = DeltaTable(temp_dir)
        assert dt.version() == 1
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_iceberg_adapter_manifest_lifecycle():
    temp_dir = tempfile.mkdtemp(prefix="iceberg_privacy_test_")
    qi_cols = ["patient_age", "pat_zip3"]

    try:
        adapter = IcebergFormatAdapter(table_uri=temp_dir, qi_columns=qi_cols, k_threshold=5)
        manifest = adapter.load_active_manifest()
        assert manifest.k_threshold == 5
        assert len(manifest.safe_intervals) == 0

        # save updated manifest
        from app.zorder_privacy_engine import PrivacyZBound
        manifest.add_interval(PrivacyZBound(file_uri="f1.parquet", z_min=100, z_max=200, record_count=20, is_safe=True))
        adapter.save_manifest(manifest)

        # reload and verify
        reloaded = adapter.load_active_manifest()
        assert len(reloaded.safe_intervals) == 1
        assert reloaded.safe_intervals[0].z_min == 100
        assert reloaded.safe_intervals[0].z_max == 200
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

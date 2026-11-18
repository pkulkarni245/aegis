"""
Full End-to-End Integration Test for Privacy Drift Interceptor.
Simulates end-to-end Lakehouse commit lifecycle:
1. Manifest Avro generation with Quasi-Identifier column bounds (age, hours_per_week).
2. Puffin stats file generation with Apache DataSketches Theta sketches.
3. CommitTableRequest dispatch to FastAPI Interceptor.
4. Validates protocol adherence:
   - Dense data passes (k_est >= 5) -> Forwarded with 200 OK.
   - Outlier drift fails (k_est < 5) -> Blocked with 400 Bad Request (NO 409).
"""

import pytest
import json
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.catalog_interceptor import app
from app.manifest_parser import ManifestWriter
from app.puffin_parser import PuffinWriter


client = TestClient(app)


def test_e2e_puffin_and_manifest_high_k_commit():
    """
    E2E Test: Commit with both Manifest Avro and Puffin Theta sketch stats.
    Dense distribution of 4,000 records.
    Quasi-Identifiers:
      age: [25, 45], NDV = 10 (from theta sketch)
      hours_per_week: [35, 45], NDV = 5 (from theta sketch)
    Expected Capacity M = 10 * 5 = 50.
    Estimated k = 4000 / 50 = 80.0 >= 5.0.
    """
    # 1. Build Puffin file with real DataSketches Theta sketches
    puffin_bytes = PuffinWriter.build_puffin_file(
        snapshot_id=5001,
        field_data={
            1: [25, 27, 30, 32, 35, 38, 40, 42, 44, 45], # 10 distinct
            2: [35, 38, 40, 42, 45],                      # 5 distinct
        }
    )

    # 2. Build Manifest Avro
    manifest_bytes = ManifestWriter.build_manifest_avro([
        {
            "file_path": "s3://warehouse/part-01.parquet",
            "record_count": 2000,
            "lower_bounds": {1: 25, 2: 35},
            "upper_bounds": {1: 45, 2: 45},
        },
        {
            "file_path": "s3://warehouse/part-02.parquet",
            "record_count": 2000,
            "lower_bounds": {1: 25, 2: 35},
            "upper_bounds": {1: 45, 2: 45},
        }
    ])
    manifest_list_bytes = ManifestWriter.build_manifest_list_avro(["s3://warehouse/metadata/manifest-e2e-dense.avro"])

    # 3. Mock storage reads
    def mock_read(uri: str):
        if "stats-dense.puffin" in uri:
            return puffin_bytes
        if "manifest-e2e-dense.avro" in uri:
            return manifest_bytes
        if "snap-dense.avro" in uri:
            return manifest_list_bytes
        return b""

    commit_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 5001,
                    "summary": {"operation": "append", "added-records": "4000"},
                    "manifest-list": "s3://warehouse/metadata/snap-dense.avro",
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 5001,
                    "statistics-path": "s3://warehouse/metadata/stats-dense.puffin",
                    "file-size-in-bytes": len(puffin_bytes),
                    "file-footer-size-in-bytes": 128,
                    "blob-metadata": []
                }
            }
        ]
    }

    mock_backend = MagicMock()
    mock_backend.status_code = 200
    mock_backend.content = b'{"status": "success", "metadata-location": "s3://warehouse/metadata/v1.json"}'
    mock_backend.headers = {"content-type": "application/json"}

    with patch("app.catalog_interceptor.storage_reader.read_bytes", side_effect=mock_read):
        with patch("httpx.AsyncClient.request", return_value=mock_backend):
            resp = client.post("/v1/namespaces/default/tables/adult_census", json=commit_payload)
            assert resp.status_code == 200


def test_e2e_puffin_and_manifest_low_k_drift_violation():
    """
    E2E Test: Commit with sparse outlier distribution.
    15 records across wide range.
    Quasi-Identifiers:
      age: [18, 90], NDV = 15
      hours_per_week: [1, 99], NDV = 15
    Capacity M = 15 * 15 = 225.
    Estimated k = 15 / 225 = 0.0667 << 5.0.
    Expected: Interceptor blocks commit with HTTP 400 Bad Request.
    """
    puffin_bytes = PuffinWriter.build_puffin_file(
        snapshot_id=5002,
        field_data={
            1: [18, 22, 28, 35, 41, 48, 55, 62, 69, 74, 80, 84, 87, 89, 90],
            2: [1, 5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 85, 90, 95, 99],
        }
    )

    manifest_bytes = ManifestWriter.build_manifest_avro([
        {
            "file_path": "s3://warehouse/sparse-outlier.parquet",
            "record_count": 15,
            "lower_bounds": {1: 18, 2: 1},
            "upper_bounds": {1: 90, 2: 99},
        }
    ])
    manifest_list_bytes = ManifestWriter.build_manifest_list_avro(["s3://warehouse/metadata/manifest-e2e-sparse.avro"])

    def mock_read(uri: str):
        if "stats-sparse.puffin" in uri:
            return puffin_bytes
        if "manifest-e2e-sparse.avro" in uri:
            return manifest_bytes
        if "snap-sparse.avro" in uri:
            return manifest_list_bytes
        return b""

    commit_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 5002,
                    "summary": {"operation": "append", "added-records": "15"},
                    "manifest-list": "s3://warehouse/metadata/snap-sparse.avro",
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 5002,
                    "statistics-path": "s3://warehouse/metadata/stats-sparse.puffin",
                    "file-size-in-bytes": len(puffin_bytes),
                    "file-footer-size-in-bytes": 128,
                    "blob-metadata": []
                }
            }
        ]
    }

    with patch("app.catalog_interceptor.storage_reader.read_bytes", side_effect=mock_read):
        resp = client.post("/v1/namespaces/default/tables/adult_census", json=commit_payload)
        assert resp.status_code == 400
        data = resp.json()
        assert "error" in data
        assert "Privacy Drift Violation" in data["error"]["message"]
        assert data["error"]["code"] == 400

"""
Unit and integration tests for FastAPI REST Catalog Interceptor.
"""

import pytest
import json
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient

from app.catalog_interceptor import app
from app.manifest_parser import ManifestWriter
from app.puffin_parser import PuffinWriter


client = TestClient(app)


def test_health_check():
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "HEALTHY"
    assert data["k_threshold"] == 5.0


def test_direct_drift_eval_endpoint():
    payload = {
        "record_count": 1000,
        "columns": [
            {"column_id": 1, "column_name": "age", "lower_bound": 25, "upper_bound": 35, "ndv": 10},
            {"column_id": 2, "column_name": "hours_per_week", "lower_bound": 40, "upper_bound": 40, "ndv": 1},
        ]
    }
    response = client.post("/drift/evaluate-direct", json=payload)
    assert response.status_code == 200
    data = response.json()
    # 1000 records / (10 * 1) = 100.0 >= 5.0
    assert data["is_compliant"] is True
    assert data["k_estimated"] == 100.0


def test_intercept_commit_blocks_privacy_drift_with_http_400():
    """
    CRITICAL PROTOCOL TEST:
    Verifies that when a commit violates k-anonymity (k_est < 5):
    1. Interceptor returns HTTP 400 Bad Request.
    2. Does NOT return HTTP 409 Conflict (which causes infinite OCC retry loops).
    3. Returns standard IcebergErrorResponse schema.
    """
    # Create synthetic sparse manifest data (10 records across wide range)
    manifest_bytes = ManifestWriter.build_manifest_avro([
        {
            "file_path": "s3://warehouse/sparse_data.parquet",
            "record_count": 10,
            "lower_bounds": {1: 18, 2: 10},
            "upper_bounds": {1: 90, 2: 95},
        }
    ])
    manifest_list_bytes = ManifestWriter.build_manifest_list_avro(["s3://warehouse/metadata/manifest-sparse.avro"])

    # Mock storage reader to return our synthetic manifest bytes
    def mock_read_bytes(uri: str):
        if "manifest-sparse.avro" in uri:
            return manifest_bytes
        if "snap-sparse.avro" in uri:
            return manifest_list_bytes
        return b""

    commit_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "requirements": [{"type": "assert-table-uuid", "uuid": "abc-123"}],
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 1001,
                    "summary": {"operation": "append", "added-records": "10"},
                    "manifest-list": "s3://warehouse/metadata/snap-sparse.avro",
                }
            }
        ]
    }

    with patch("app.catalog_interceptor.storage_reader.read_bytes", side_effect=mock_read_bytes):
        response = client.post("/v1/namespaces/default/tables/adult_census", json=commit_payload)

        # Assert status code is strictly HTTP 400 Bad Request
        assert response.status_code == 400, f"Expected HTTP 400, got {response.status_code}"
        assert response.status_code != 409, "CRITICAL BUG: Must NOT return 409 Conflict!"

        body = response.json()
        assert "error" in body
        assert "Privacy Drift Violation" in body["error"]["message"]
        assert body["error"]["type"] == "PrivacyDriftViolationException"
        assert body["error"]["code"] == 400


def test_intercept_commit_approves_dense_commit():
    """
    Verifies that when a commit satisfies k-anonymity (k_est >= 5):
    1. Interceptor forwards to backend catalog.
    2. Returns backend catalog's 200 OK.
    """
    manifest_bytes = ManifestWriter.build_manifest_avro([
        {
            "file_path": "s3://warehouse/dense_data.parquet",
            "record_count": 5000,
            "lower_bounds": {1: 30, 2: 40},
            "upper_bounds": {1: 35, 2: 42},
        }
    ])
    manifest_list_bytes = ManifestWriter.build_manifest_list_avro(["s3://warehouse/metadata/manifest-dense.avro"])

    def mock_read_bytes(uri: str):
        if "manifest-dense.avro" in uri:
            return manifest_bytes
        if "snap-dense.avro" in uri:
            return manifest_list_bytes
        return b""

    commit_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "requirements": [{"type": "assert-table-uuid", "uuid": "abc-123"}],
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 1002,
                    "summary": {"operation": "append", "added-records": "5000"},
                    "manifest-list": "s3://warehouse/metadata/snap-dense.avro",
                }
            }
        ]
    }

    mock_backend_response = MagicMock()
    mock_backend_response.status_code = 200
    mock_backend_response.content = json.dumps({"metadata-location": "s3://warehouse/meta/v2.json"}).encode("utf-8")
    mock_backend_response.headers = {"content-type": "application/json"}

    with patch("app.catalog_interceptor.storage_reader.read_bytes", side_effect=mock_read_bytes):
        with patch("httpx.AsyncClient.request", return_value=mock_backend_response):
            response = client.post("/v1/namespaces/default/tables/adult_census", json=commit_payload)
            assert response.status_code == 200
            assert "metadata-location" in response.json()

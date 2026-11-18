"""
run_standalone_demo.py
======================
Standalone live execution runner for the Privacy Drift Interceptor PoC.
Spins up both the Mock Iceberg REST Catalog and FastAPI Interceptor Gateway locally,
seeds the UCI Adult Census dataset with Puffin DataSketches Theta sketches and Manifest MBRs,
and executes live commits demonstrating both Approved (k >= 5) and Blocked (k < 5) scenarios.
"""

import os
import sys
import time
import json
import uvicorn
import requests
import threading
import subprocess
from typing import Dict, Any

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.mock_iceberg_catalog import mock_catalog_app
from app.catalog_interceptor import app as interceptor_app
from app.manifest_parser import ManifestWriter
from app.puffin_parser import PuffinWriter
from scripts.adult_census_downloader import download_or_generate_adult_census


WAREHOUSE_DIR = "/tmp/privacy_drift_warehouse"
METADATA_DIR = os.path.join(WAREHOUSE_DIR, "default", "adult_census", "metadata")


class ServerThread(threading.Thread):
    def __init__(self, app, host: str, port: int):
        super().__init__()
        self.host = host
        self.port = port
        self.config = uvicorn.Config(app, host=host, port=port, log_level="warning")
        self.server = uvicorn.Server(self.config)
        self.daemon = True

    def run(self):
        self.server.run()

    def stop(self):
        self.server.should_exit = True


def wait_for_endpoint(url: str, timeout: float = 10.0) -> bool:
    start_time = time.time()
    while time.time() - start_time < timeout:
        try:
            r = requests.get(url, timeout=1)
            if r.status_code in (200, 404):
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def run_live_demo():
    print("=" * 80)
    print("   APACHE ICEBERG INLINE PRIVACY DRIFT INTERCEPTOR - STANDALONE EXECUTION")
    print("=" * 80)

    os.makedirs(METADATA_DIR, exist_ok=True)
    os.environ["BACKEND_CATALOG_URL"] = "http://127.0.0.1:8182"
    os.environ["PRIVACY_K_THRESHOLD"] = "5.0"

    print("\n[STEP 1] Starting Background Services...")
    # 1. Start Mock Iceberg REST Catalog on 8182
    backend_server = ServerThread(mock_catalog_app, host="127.0.0.1", port=8182)
    backend_server.start()
    print(" -> Backend Iceberg REST Catalog started on http://127.0.0.1:8182")

    # 2. Start Privacy Drift Interceptor Gateway on 8181
    interceptor_server = ServerThread(interceptor_app, host="127.0.0.1", port=8181)
    interceptor_server.start()
    print(" -> Privacy Drift Interceptor Gateway started on http://127.0.0.1:8181")

    # Wait for readiness
    if not wait_for_endpoint("http://127.0.0.1:8182/v1/config"):
        print("Error: Backend catalog failed to start.")
        return False
    if not wait_for_endpoint("http://127.0.0.1:8181/health"):
        print("Error: Interceptor gateway failed to start.")
        return False

    print(" -> Both services are healthy and responsive!\n")

    # 3. Download / prepare Adult Census dataset
    print("[STEP 2] Preparing UCI Adult Census Dataset...")
    csv_file = download_or_generate_adult_census("/tmp/adult_census_demo.csv", sample_size=10000)
    print(f" -> Dataset ready at {csv_file}\n")

    # -------------------------------------------------------------------------
    # TRANSACTION 1: Baseline Seed Table Commit
    # -------------------------------------------------------------------------
    print("-" * 80)
    print("[TRANSACTION 1] BASELINE SEED TABLE COMMIT (10,000 Adult Census Records)")
    print("-" * 80)

    # 1. Build Puffin Statistics with real Apache DataSketches Theta sketch
    seed_puffin_file = os.path.join(METADATA_DIR, "stats-seed.puffin")
    # Ages 18-80 (63 distinct), Hours 1-99 (8 discrete values: 20,35,40,45,50,55,60,80)
    seed_ages = [min(80, max(18, 20 + (i % 61))) for i in range(10000)]
    seed_hours = [[20, 35, 40, 40, 40, 45, 50, 60][i % 8] for i in range(10000)]
    puffin_bytes = PuffinWriter.build_puffin_file(
        snapshot_id=10001,
        field_data={1: seed_ages, 2: seed_hours}
    )
    with open(seed_puffin_file, "wb") as f:
        f.write(puffin_bytes)

    # 2. Build Manifest Avro with MBR column bounds
    seed_manifest_file = os.path.join(METADATA_DIR, "manifest-seed.avro")
    manifest_bytes = ManifestWriter.build_manifest_avro([
        {
            "file_path": f"{WAREHOUSE_DIR}/default/adult_census/data/part-001.parquet",
            "record_count": 10000,
            "lower_bounds": {1: min(seed_ages), 2: min(seed_hours)},
            "upper_bounds": {1: max(seed_ages), 2: max(seed_hours)},
        }
    ])
    with open(seed_manifest_file, "wb") as f:
        f.write(manifest_bytes)

    # 3. Build Manifest List Avro
    seed_snap_file = os.path.join(METADATA_DIR, "snap-seed.avro")
    snap_bytes = ManifestWriter.build_manifest_list_avro([seed_manifest_file])
    with open(seed_snap_file, "wb") as f:
        f.write(snap_bytes)

    # 4. Dispatch CommitTableRequest through the Interceptor
    seed_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 10001,
                    "summary": {"operation": "append", "added-records": "10000"},
                    "manifest-list": seed_snap_file,
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 10001,
                    "statistics-path": seed_puffin_file,
                    "file-size-in-bytes": len(puffin_bytes),
                    "file-footer-size-in-bytes": 256,
                    "blob-metadata": []
                }
            }
        ]
    }

    print(" -> Sending CommitTableRequest to Interceptor (POST http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census)...")
    resp = requests.post("http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census", json=seed_payload)
    print(f" -> Response Status Code: {resp.status_code}")
    print(f" -> Response Body: {resp.text}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
    print(" -> [PASS] Baseline seed commit successfully approved and forwarded to Iceberg Catalog!\n")

    # -------------------------------------------------------------------------
    # TRANSACTION 2: SCENARIO A - Dense / High-K Append (Compliant)
    # -------------------------------------------------------------------------
    print("-" * 80)
    print("[TRANSACTION 2] SCENARIO A: Dense High-K Append (3,000 clustered records)")
    print("Expected: k_est >= 5.0 -> Interceptor APPROVES with HTTP 200 OK")
    print("-" * 80)

    dense_ages = [30 + (i % 6) for i in range(3000)] # 6 distinct: 30..35
    dense_hours = [[40, 41, 42][i % 3] for i in range(3000)] # 3 distinct: 40..42

    dense_puffin_file = os.path.join(METADATA_DIR, "stats-dense.puffin")
    with open(dense_puffin_file, "wb") as f:
        f.write(PuffinWriter.build_puffin_file(10002, {1: dense_ages, 2: dense_hours}))

    dense_manifest_file = os.path.join(METADATA_DIR, "manifest-dense.avro")
    with open(dense_manifest_file, "wb") as f:
        f.write(ManifestWriter.build_manifest_avro([
            {
                "file_path": f"{WAREHOUSE_DIR}/default/adult_census/data/part-dense.parquet",
                "record_count": 3000,
                "lower_bounds": {1: 30, 2: 40},
                "upper_bounds": {1: 35, 2: 42},
            }
        ]))

    dense_snap_file = os.path.join(METADATA_DIR, "snap-dense.avro")
    with open(dense_snap_file, "wb") as f:
        f.write(ManifestWriter.build_manifest_list_avro([dense_manifest_file]))

    dense_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 10002,
                    "summary": {"operation": "append", "added-records": "3000"},
                    "manifest-list": dense_snap_file,
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 10002,
                    "statistics-path": dense_puffin_file,
                    "file-size-in-bytes": 512,
                    "file-footer-size-in-bytes": 128,
                    "blob-metadata": []
                }
            }
        ]
    }

    print(" -> Sending CommitTableRequest for Dense Append...")
    resp = requests.post("http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census", json=dense_payload)
    print(f" -> Response Status Code: {resp.status_code}")
    print(f" -> Response Body: {resp.text}")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}"
    print(" -> [VERIFIED] Scenario A successfully passed with HTTP 200 OK!\n")

    # -------------------------------------------------------------------------
    # TRANSACTION 3: SCENARIO B - Sparse Outlier Drift Append (Violation)
    # -------------------------------------------------------------------------
    print("-" * 80)
    print("[TRANSACTION 3] SCENARIO B: Sparse Outlier Append (12 records across wide space)")
    print("Expected: k_est < 5.0 -> Interceptor BLOCKS with HTTP 400 Bad Request (NO 409)")
    print("-" * 80)

    sparse_ages = [18, 24, 31, 39, 47, 54, 62, 71, 79, 84, 88, 90] # 12 distinct
    sparse_hours = [5, 12, 22, 33, 44, 55, 66, 75, 82, 89, 94, 99] # 12 distinct

    sparse_puffin_file = os.path.join(METADATA_DIR, "stats-sparse.puffin")
    with open(sparse_puffin_file, "wb") as f:
        f.write(PuffinWriter.build_puffin_file(10003, {1: sparse_ages, 2: sparse_hours}))

    sparse_manifest_file = os.path.join(METADATA_DIR, "manifest-sparse.avro")
    with open(sparse_manifest_file, "wb") as f:
        f.write(ManifestWriter.build_manifest_avro([
            {
                "file_path": f"{WAREHOUSE_DIR}/default/adult_census/data/part-sparse.parquet",
                "record_count": 12,
                "lower_bounds": {1: 18, 2: 5},
                "upper_bounds": {1: 90, 2: 99},
            }
        ]))

    sparse_snap_file = os.path.join(METADATA_DIR, "snap-sparse.avro")
    with open(sparse_snap_file, "wb") as f:
        f.write(ManifestWriter.build_manifest_list_avro([sparse_manifest_file]))

    sparse_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 10003,
                    "summary": {"operation": "append", "added-records": "12"},
                    "manifest-list": sparse_snap_file,
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 10003,
                    "statistics-path": sparse_puffin_file,
                    "file-size-in-bytes": 512,
                    "file-footer-size-in-bytes": 128,
                    "blob-metadata": []
                }
            }
        ]
    }

    print(" -> Sending CommitTableRequest for Sparse Outlier Append...")
    resp = requests.post("http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census", json=sparse_payload)
    print(f" -> Response Status Code: {resp.status_code}")
    print(f" -> Response Body: {resp.text}")

    # Check Protocol Rules
    assert resp.status_code == 400, f"PROTOCOL VIOLATION: Expected HTTP 400 Bad Request, got {resp.status_code}"
    assert resp.status_code != 409, "CRITICAL ERROR: Returned HTTP 409 Conflict, which causes OCC retry loops!"
    
    error_json = resp.json()
    assert error_json["error"]["type"] == "PrivacyDriftViolationException"
    assert error_json["error"]["code"] == 400
    print(" -> [VERIFIED] Scenario B successfully BLOCKED with HTTP 400 Bad Request and zero OCC retries!\n")

    # -------------------------------------------------------------------------
    # Interceptor History Inspection
    # -------------------------------------------------------------------------
    print("-" * 80)
    print("[AUDIT & METRICS] Interceptor Inspection History")
    print("-" * 80)
    history_resp = requests.get("http://127.0.0.1:8181/drift/history")
    history_data = history_resp.json()
    print(json.dumps(history_data, indent=2))

    print("\n" + "=" * 80)
    print("   ALL PRIVACY DRIFT INTERCEPTOR SCENARIOS COMPLETED & FULLY VERIFIED!")
    print("=" * 80)


if __name__ == "__main__":
    run_live_demo()

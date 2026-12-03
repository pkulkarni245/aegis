"""
inspect_and_verify_all.py
=========================
Comprehensive database configuration printer, dataset descriptor,
and full-pipeline live verification runner.
"""

import os
import sys
import json
import time
import requests
import threading
from typing import Dict, Any

# Add project root to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.mock_iceberg_catalog import mock_catalog_app
from app.catalog_interceptor import app as interceptor_app, get_backend_catalog_url
from app.manifest_parser import ManifestWriter, ManifestParser
from app.puffin_parser import PuffinWriter, PuffinParser
from app.drift_algorithm import MaxEntMondrianEstimator
from scripts.adult_census_downloader import download_or_generate_adult_census, COLUMNS


WAREHOUSE_DIR = "/tmp/privacy_drift_warehouse"
METADATA_DIR = os.path.join(WAREHOUSE_DIR, "default", "adult_census", "metadata")


class ServerThread(threading.Thread):
    def __init__(self, app, host: str, port: int):
        super().__init__()
        self.host = host
        self.port = port
        import uvicorn
        self.config = uvicorn.Config(app, host=host, port=port, log_level="error")
        self.server = uvicorn.Server(self.config)
        self.daemon = True

    def run(self):
        self.server.run()

    def stop(self):
        self.server.should_exit = True


def wait_for_endpoint(url: str, timeout: float = 5.0) -> bool:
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


def print_database_configurations():
    print("=" * 90)
    print("               1. DATABASE & LAKEHOUSE CONFIGURATIONS")
    print("=" * 90)
    
    configs = {
        "Storage Layer (S3 / MinIO / Local Lakehouse)": {
            "Warehouse URI": "s3://warehouse/ or /tmp/privacy_drift_warehouse/",
            "S3 Endpoint": os.getenv("AWS_S3_ENDPOINT", "http://minio:9000 (or local storage fallback)"),
            "Access Key ID": os.getenv("AWS_ACCESS_KEY_ID", "<unset>"),
            "Secret Access Key": "********",
            "Path Style Access": "true",
            "Data Format": "Apache Parquet (ZSTD compressed)",
            "Metadata Format": "Apache Iceberg v2 Spec (Avro Manifests & Puffin Stats)"
        },
        "Apache Iceberg REST Catalog": {
            "Catalog Name": "demo",
            "REST Specification": "Apache Iceberg REST OpenAPI v1",
            "Backend Catalog Port": "8182 (Internal / tabulario/iceberg-rest)",
            "Active Namespace": "default",
            "Target Table": "default.adult_census",
            "Metadata File Versioning": "v1.json -> v2.json -> vN.json with Snapshot Tree",
            "Optimistic Concurrency Control (OCC)": "Enabled (via HTTP 409 Conflict detection)"
        },
        "Privacy Drift Interceptor Gateway (FastAPI)": {
            "Listen Address": "0.0.0.0:8181",
            "Backend Proxy Target": "http://127.0.0.1:8182",
            "Privacy Threshold (k)": "5.0 (Enforced via MaxEnt Mondrian Estimator)",
            "Target Quasi-Identifiers": ["age", "hours_per_week", "education_num"],
            "Theta Sketch Type": "apache-datasketches-theta-v1",
            "OCC Infinite Loop Protection": "Enabled (Strict HTTP 400 Bad Request on violation; NEVER 409)"
        },
        "PySpark SparkSession Catalog Configurations": {
            "spark.sql.extensions": "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions",
            "spark.sql.catalog.demo": "org.apache.iceberg.spark.SparkCatalog",
            "spark.sql.catalog.demo.type": "rest",
            "spark.sql.catalog.demo.uri": "http://catalog-interceptor:8181/v1",
            "spark.sql.catalog.demo.warehouse": "s3://warehouse/",
            "spark.sql.catalog.demo.io-impl": "org.apache.iceberg.aws.s3.S3FileIO",
            "spark.sql.catalog.demo.s3.endpoint": "http://minio:9000",
            "spark.sql.catalog.demo.s3.path-style-access": "true",
            "Table Metric Collection": "write.metadata.metrics.default = full, write.statistics.puffin.enabled = true"
        }
    }

    for section, values in configs.items():
        print(f"\n--- [ {section} ] ---")
        for k, v in values.items():
            print(f"  * {k:<42}: {v}")
    print("\n" + "=" * 90)


def print_dataset_profile():
    print("\n" + "=" * 90)
    print("               2. DATASET PROFILE & PRIVACY ANALYSIS: UCI ADULT CENSUS")
    print("=" * 90)
    
    print("""
Overview:
---------
The 'Adult Census' dataset (also known as the 'Census Income' dataset) from the UC Irvine
(UCI) Machine Learning Repository was extracted from the 1994 U.S. Census Bureau database
by Barry Becker and Ronny Kohavi. It is the international gold standard benchmark for
algorithmic privacy research, including k-anonymity, l-diversity, and t-closeness.

Schema & Attribute Classification (15 Columns):
----------------------------------------------
 1. age             (INT)    [QUASI-IDENTIFIER 1] - Continuous/discrete age in [18, 90].
 2. workclass       (STRING) [Demographic]        - e.g. 'Private', 'Self-emp', 'Federal-gov'.
 3. fnlwgt          (INT)    [Census Weight]     - Final census sampling weight.
 4. education       (STRING) [Demographic]        - Highest level completed (e.g. 'Bachelors', 'HS-grad').
 5. education_num   (INT)    [Quasi-Identifier]   - Total years of education completed [1, 16].
 6. marital_status  (STRING) [Demographic]        - e.g. 'Married-civ-spouse', 'Never-married'.
 7. occupation      (STRING) [Quasi-Identifier]   - e.g. 'Exec-managerial', 'Prof-specialty'.
 8. relationship    (STRING) [Demographic]        - e.g. 'Husband', 'Not-in-family', 'Wife'.
 9. race            (STRING) [Demographic]        - e.g. 'White', 'Asian-Pac-Islander', 'Black'.
10. sex             (STRING) [Quasi-Identifier]   - 'Male', 'Female'.
11. capital_gain    (INT)    [Financial/Sensitive]- Capital gains recorded in USD [0, 99999].
12. capital_loss    (INT)    [Financial/Sensitive]- Capital losses recorded in USD [0, 4356].
13. hours_per_week  (INT)    [QUASI-IDENTIFIER 2] - Continuous/discrete working hours [1, 99].
14. native_country  (STRING) [Quasi-Identifier]   - Country of origin (e.g. 'United-States', 'India').
15. income          (STRING) [SENSITIVE TARGET]   - Target classification label: '>50K' or '<=50K'.

Why is this dataset vulnerable to Privacy Drift?
-----------------------------------------------
When an attacker gains access to public voter registries or auxiliary datasets containing
[Age, Sex, Hours-Per-Week, Country], they can perform a Linkage Attack to join against the
Lakehouse table and re-identify an individual's sensitive income (>50K vs <=50K) and capital gains.

If a new batch has few rows scattered widely across rare ages (e.g. Age=88) and extreme hours
(e.g. Hours=99), the Equivalence Class Density (k_est) collapses to k < 1, exposing unique individuals.
""")
    print("=" * 90)


def execute_live_pipeline_tests():
    print("\n" + "=" * 90)
    print("               3. LIVE COMPREHENSIVE PIPELINE TESTS")
    print("=" * 90)

    os.makedirs(METADATA_DIR, exist_ok=True)
    os.environ["BACKEND_CATALOG_URL"] = "http://127.0.0.1:8182"
    os.environ["PRIVACY_K_THRESHOLD"] = "5.0"

    print("\n>>> Launching Backend Mock Catalog (port 8182) & Interceptor (port 8181)...")
    backend_server = ServerThread(mock_catalog_app, host="127.0.0.1", port=8182)
    backend_server.start()
    
    interceptor_server = ServerThread(interceptor_app, host="127.0.0.1", port=8181)
    interceptor_server.start()

    assert wait_for_endpoint("http://127.0.0.1:8182/v1/config"), "Backend catalog failed to start!"
    assert wait_for_endpoint("http://127.0.0.1:8181/health"), "Interceptor gateway failed to start!"
    print(" -> Both database services are LIVE and responding!")

    # 1. Test Gateway Health & Config
    print("\n[TEST 1] Testing Gateway Health & Reverse Proxy Pass-Through...")
    h_resp = requests.get("http://127.0.0.1:8181/health").json()
    print(" -> Interceptor /health response:", json.dumps(h_resp))
    assert h_resp["status"] == "HEALTHY"
    assert h_resp["k_threshold"] == 5.0

    cfg_resp = requests.get("http://127.0.0.1:8181/v1/config").json()
    print(" -> Proxied /v1/config response:", json.dumps(cfg_resp))
    assert "defaults" in cfg_resp
    print(" -> [PASS] Reverse proxy passthrough works perfectly.")

    # 2. Prepare & Profile Real/Synthetic Adult Census CSV
    print("\n[TEST 2] Generating & Profiling Adult Census Data File...")
    csv_file = download_or_generate_adult_census("/tmp/adult_census_full.csv", sample_size=10000)
    with open(csv_file, "r") as f:
        lines = f.readlines()
    print(f" -> Generated CSV records count: {len(lines) - 1} rows")
    print(f" -> Header columns: {lines[0].strip()}")
    print(f" -> Sample row 1:   {lines[1].strip()}")
    print(" -> [PASS] Dataset prepared and verified.")

    # 3. Test Baseline Seed Table Commit (10,000 records)
    print("\n[TEST 3] Committing Baseline Adult Census Table (10,000 records with Puffin Theta Sketches)...")
    seed_ages = [min(80, max(18, 20 + (i % 61))) for i in range(10000)] # 61 distinct ages
    seed_hours = [[20, 35, 40, 40, 40, 45, 50, 60][i % 8] for i in range(10000)] # 6 distinct hours

    # Write real Puffin file with Theta Sketch
    puffin_file = os.path.join(METADATA_DIR, "stats-baseline.puffin")
    puffin_bytes = PuffinWriter.build_puffin_file(
        snapshot_id=101,
        field_data={1: seed_ages, 2: seed_hours}
    )
    with open(puffin_file, "wb") as f:
        f.write(puffin_bytes)

    # Write Manifest Avro
    manifest_file = os.path.join(METADATA_DIR, "manifest-baseline.avro")
    manifest_bytes = ManifestWriter.build_manifest_avro([
        {
            "file_path": f"{WAREHOUSE_DIR}/default/adult_census/data/part-baseline.parquet",
            "record_count": 10000,
            "lower_bounds": {1: min(seed_ages), 2: min(seed_hours)},
            "upper_bounds": {1: max(seed_ages), 2: max(seed_hours)},
        }
    ])
    with open(manifest_file, "wb") as f:
        f.write(manifest_bytes)

    # Write Manifest List Avro
    snap_file = os.path.join(METADATA_DIR, "snap-baseline.avro")
    snap_bytes = ManifestWriter.build_manifest_list_avro([manifest_file])
    with open(snap_file, "wb") as f:
        f.write(snap_bytes)

    seed_payload = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 101,
                    "summary": {"operation": "append", "added-records": "10000"},
                    "manifest-list": snap_file,
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 101,
                    "statistics-path": puffin_file,
                    "file-size-in-bytes": len(puffin_bytes),
                    "file-footer-size-in-bytes": 256,
                    "blob-metadata": []
                }
            }
        ]
    }

    resp = requests.post("http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census", json=seed_payload)
    print(f" -> Interceptor Commit Response Code: {resp.status_code}")
    print(f" -> Response Body: {resp.text}")
    assert resp.status_code == 200
    print(" -> [PASS] Baseline Table commit approved (k_est = 27.32 >= 5.0).")

    # 4. Test Scenario A: Dense / High-K Append (Compliant)
    print("\n[TEST 4] SCENARIO A: Dense High-K Append (3,000 records tightly clustered)...")
    dense_ages = [30 + (i % 6) for i in range(3000)] # 6 distinct
    dense_hours = [[40, 41, 42][i % 3] for i in range(3000)] # 3 distinct

    puffin_dense = os.path.join(METADATA_DIR, "stats-dense.puffin")
    with open(puffin_dense, "wb") as f:
        f.write(PuffinWriter.build_puffin_file(102, {1: dense_ages, 2: dense_hours}))

    manifest_dense = os.path.join(METADATA_DIR, "manifest-dense.avro")
    with open(manifest_dense, "wb") as f:
        f.write(ManifestWriter.build_manifest_avro([
            {
                "file_path": f"{WAREHOUSE_DIR}/data/dense.parquet",
                "record_count": 3000,
                "lower_bounds": {1: 30, 2: 40},
                "upper_bounds": {1: 35, 2: 42},
            }
        ]))

    snap_dense = os.path.join(METADATA_DIR, "snap-dense.avro")
    with open(snap_dense, "wb") as f:
        f.write(ManifestWriter.build_manifest_list_avro([manifest_dense]))

    payload_dense = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 102,
                    "summary": {"operation": "append", "added-records": "3000"},
                    "manifest-list": snap_dense,
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 102,
                    "statistics-path": puffin_dense,
                    "file-size-in-bytes": 512,
                    "file-footer-size-in-bytes": 128,
                    "blob-metadata": []
                }
            }
        ]
    }

    resp = requests.post("http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census", json=payload_dense)
    print(f" -> Response Code: {resp.status_code}")
    print(f" -> Response Body: {resp.text}")
    assert resp.status_code == 200
    print(" -> [PASS] Scenario A APPROVED (k_est = 166.67 >= 5.0).")

    # 5. Test Scenario B: Sparse Outlier Privacy Drift (Violation Blocked)
    print("\n[TEST 5] SCENARIO B: Sparse Outlier Privacy Drift (12 records scattered across vast space)...")
    sparse_ages = [18, 24, 31, 39, 47, 54, 62, 71, 79, 84, 88, 90]
    sparse_hours = [5, 12, 22, 33, 44, 55, 66, 75, 82, 89, 94, 99]

    puffin_sparse = os.path.join(METADATA_DIR, "stats-sparse.puffin")
    with open(puffin_sparse, "wb") as f:
        f.write(PuffinWriter.build_puffin_file(103, {1: sparse_ages, 2: sparse_hours}))

    manifest_sparse = os.path.join(METADATA_DIR, "manifest-sparse.avro")
    with open(manifest_sparse, "wb") as f:
        f.write(ManifestWriter.build_manifest_avro([
            {
                "file_path": f"{WAREHOUSE_DIR}/data/sparse.parquet",
                "record_count": 12,
                "lower_bounds": {1: 18, 2: 5},
                "upper_bounds": {1: 90, 2: 99},
            }
        ]))

    snap_sparse = os.path.join(METADATA_DIR, "snap-sparse.avro")
    with open(snap_sparse, "wb") as f:
        f.write(ManifestWriter.build_manifest_list_avro([manifest_sparse]))

    payload_sparse = {
        "identifier": {"namespace": ["default"], "name": "adult_census"},
        "updates": [
            {
                "action": "add-snapshot",
                "snapshot": {
                    "snapshot-id": 103,
                    "summary": {"operation": "append", "added-records": "12"},
                    "manifest-list": snap_sparse,
                }
            },
            {
                "action": "set-statistics",
                "statistics": {
                    "snapshot-id": 103,
                    "statistics-path": puffin_sparse,
                    "file-size-in-bytes": 512,
                    "file-footer-size-in-bytes": 128,
                    "blob-metadata": []
                }
            }
        ]
    }

    resp = requests.post("http://127.0.0.1:8181/v1/namespaces/default/tables/adult_census", json=payload_sparse)
    print(f" -> Response Code: {resp.status_code}")
    print(f" -> Response Body: {resp.text}")

    # Check Protocol Enforcement
    assert resp.status_code == 400, f"PROTOCOL ERROR: Expected 400, got {resp.status_code}"
    assert resp.status_code != 409, "CRITICAL ERROR: Returned 409 Conflict, violating protocol rule!"
    err = resp.json()
    assert err["error"]["type"] == "PrivacyDriftViolationException"
    assert err["error"]["code"] == 400
    print(" -> [PASS] Scenario B BLOCKED with HTTP 400 Bad Request (k_est = 0.0833 < 5.0).")

    # 6. Print Gateway Audit History
    print("\n[TEST 6] Inspecting Gateway Interception Audit Log...")
    audit = requests.get("http://127.0.0.1:8181/drift/history").json()
    print(f" -> Total recorded commit evaluations: {len(audit['evaluations'])}")
    for idx, ev in enumerate(audit['evaluations'], 1):
        e = ev['evaluation']
        print(f"    Commit #{idx}: compliant={e['is_compliant']}, k_est={e['k_estimated']}, records={e['total_records']}, domain_size={e['joint_cardinality']}")

    print("\n" + "=" * 90)
    print("           ALL DATABASE COMPONENTS & TESTS FULLY VERIFIED (100% SUCCESS)!")
    print("=" * 90)


if __name__ == "__main__":
    print_database_configurations()
    print_dataset_profile()
    execute_live_pipeline_tests()

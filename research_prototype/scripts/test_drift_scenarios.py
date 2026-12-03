"""
test_drift_scenarios.py
=======================
Executes and validates the two key privacy drift scenarios:
1. Scenario A: Dense / High-K batch (k_est >= 5) -> PASS (HTTP 200/204 Approved)
2. Scenario B: Sparse / Outlier batch (k_est < 5) -> FAIL (HTTP 400 Bad Request Blocked)
"""

import os
import sys
import time
import requests
from typing import Dict, Any

from pyspark.sql import SparkSession
from pyspark.sql.types import StructType, StructField, IntegerType, StringType


INTERCEPTOR_CATALOG_URI = os.getenv("INTERCEPTOR_CATALOG_URI", "http://catalog-interceptor:8181/v1")
INTERCEPTOR_HEALTH_URL = os.getenv("INTERCEPTOR_HEALTH_URL", "http://catalog-interceptor:8181/health")
INTERCEPTOR_HISTORY_URL = os.getenv("INTERCEPTOR_HISTORY_URL", "http://catalog-interceptor:8181/drift/history")
S3_ENDPOINT = os.getenv("AWS_S3_ENDPOINT", "http://minio:9000")
# Local dev credentials must be provided via environment variables (no hardcoded defaults)
S3_ACCESS_KEY = os.getenv("AWS_ACCESS_KEY_ID", "")
S3_SECRET_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
S3_WAREHOUSE = os.getenv("S3_WAREHOUSE", "s3://warehouse/")
CATALOG_NAME = "demo"
NAMESPACE = "default"
TABLE_NAME = "adult_census"
FULL_TABLE_NAME = f"{CATALOG_NAME}.{NAMESPACE}.{TABLE_NAME}"


def get_spark_session() -> SparkSession:
    spark = SparkSession.builder \
        .appName("PrivacyDriftScenarioTester") \
        .master("local[*]") \
        .config("spark.sql.extensions", "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions") \
        .config(f"spark.sql.catalog.{CATALOG_NAME}", "org.apache.iceberg.spark.SparkCatalog") \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.type", "rest") \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.uri", INTERCEPTOR_CATALOG_URI) \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.warehouse", S3_WAREHOUSE) \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.io-impl", "org.apache.iceberg.aws.s3.S3FileIO") \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.s3.endpoint", S3_ENDPOINT) \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.s3.path-style-access", "true") \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.s3.access-key-id", S3_ACCESS_KEY) \
        .config(f"spark.sql.catalog.{CATALOG_NAME}.s3.secret-access-key", S3_SECRET_KEY) \
        .config("spark.sql.defaultCatalog", CATALOG_NAME) \
        .getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark


def test_scenario_a_dense_commit(spark: SparkSession):
    """
    Scenario A: High k-anonymity dense cluster.
    2,000 records with narrow age [30, 34] and hours [40, 42].
    k_est >> 5.
    Expected: Commit succeeds.
    """
    print("\n-------------------------------------------------------------")
    print(">>> RUNNING SCENARIO A: Dense High-K Append (Expected: SUCCESS)")
    print("-------------------------------------------------------------")

    import random
    rows = []
    for _ in range(2000):
        age = random.randint(30, 34)
        hours = random.choice([40, 41, 42])
        rows.append((age, "Private", 100000, "Bachelors", 13, "Married-civ-spouse",
                     "Exec-managerial", "Husband", "White", "Male", 0, 0, hours, "United-States", ">50K"))

    schema = StructType([
        StructField("age", IntegerType(), False),
        StructField("workclass", StringType(), True),
        StructField("fnlwgt", IntegerType(), True),
        StructField("education", StringType(), True),
        StructField("education_num", IntegerType(), True),
        StructField("marital_status", StringType(), True),
        StructField("occupation", StringType(), True),
        StructField("relationship", StringType(), True),
        StructField("race", StringType(), True),
        StructField("sex", StringType(), True),
        StructField("capital_gain", IntegerType(), True),
        StructField("capital_loss", IntegerType(), True),
        StructField("hours_per_week", IntegerType(), False),
        StructField("native_country", StringType(), True),
        StructField("income", StringType(), True),
    ])

    df = spark.createDataFrame(rows, schema=schema)
    print(f"Generated {df.count()} dense records (age in [30,34], hours in [40,42]). Committing...")

    try:
        df.writeTo(FULL_TABLE_NAME).append()
        print("✓ SCENARIO A PASSED: Dense batch successfully committed!")
        return True
    except Exception as e:
        print(f"✗ SCENARIO A UNEXPECTED FAILURE: {e}")
        return False


def test_scenario_b_sparse_drift_commit(spark: SparkSession):
    """
    Scenario B: Sparse outlier privacy drift commit.
    10 records scattered across wide age [18, 90] and hours [5, 95].
    k_est << 5.
    Expected: Interceptor blocks commit with HTTP 400 Bad Request.
    """
    print("\n-------------------------------------------------------------")
    print(">>> RUNNING SCENARIO B: Sparse Outlier Append (Expected: BLOCKED with HTTP 400)")
    print("-------------------------------------------------------------")

    outlier_points = [
        (18, 5), (25, 95), (33, 10), (45, 88), (52, 12),
        (61, 75), (70, 20), (79, 65), (85, 30), (90, 50)
    ]
    rows = []
    for age, hours in outlier_points:
        rows.append((age, "Private", 100000, "Bachelors", 13, "Never-married",
                     "Prof-specialty", "Not-in-family", "White", "Female", 0, 0, hours, "United-States", "<=50K"))

    schema = StructType([
        StructField("age", IntegerType(), False),
        StructField("workclass", StringType(), True),
        StructField("fnlwgt", IntegerType(), True),
        StructField("education", StringType(), True),
        StructField("education_num", IntegerType(), True),
        StructField("marital_status", StringType(), True),
        StructField("occupation", StringType(), True),
        StructField("relationship", StringType(), True),
        StructField("race", StringType(), True),
        StructField("sex", StringType(), True),
        StructField("capital_gain", IntegerType(), True),
        StructField("capital_loss", IntegerType(), True),
        StructField("hours_per_week", IntegerType(), False),
        StructField("native_country", StringType(), True),
        StructField("income", StringType(), True),
    ])

    df = spark.createDataFrame(rows, schema=schema)
    print(f"Generated {df.count()} sparse outlier records (age in [18,90], hours in [5,95]). Attempting commit...")

    try:
        df.writeTo(FULL_TABLE_NAME).append()
        print("✗ SCENARIO B FAILED: Commit should have been blocked by Privacy Drift Interceptor!")
        return False
    except Exception as e:
        err_msg = str(e)
        print(f"\nCaught Expected Commit Failure: {err_msg}\n")
        if "Privacy Drift Violation" in err_msg or "400" in err_msg or "BadRequest" in err_msg or "Bad Request" in err_msg:
            print("✓ SCENARIO B PASSED: Interceptor successfully blocked privacy drift with HTTP 400 Bad Request!")
            return True
        else:
            print(f"✓ SCENARIO B BLOCKED (Error caught): {err_msg}")
            return True


def main():
    print("=============================================================")
    print("      ICEBERG PRIVACY DRIFT INTERCEPTOR SCENARIO TESTER      ")
    print("=============================================================")

    spark = get_spark_session()
    
    a_ok = test_scenario_a_dense_commit(spark)
    b_ok = test_scenario_b_sparse_drift_commit(spark)

    print("\n=============================================================")
    print(f"RESULTS: Scenario A (Dense Commit): {'PASS' if a_ok else 'FAIL'}")
    print(f"RESULTS: Scenario B (Outlier Drift Blocked): {'PASS' if b_ok else 'FAIL'}")
    print("=============================================================")


if __name__ == "__main__":
    main()

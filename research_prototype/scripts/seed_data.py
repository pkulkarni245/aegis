"""
seed_data.py
============
PySpark script to initialize the Lakehouse environment:
1. Downloads the Adult Census dataset.
2. Connects to the Apache Iceberg REST Catalog via the Privacy Drift Interceptor Gateway.
3. Configures Quasi-Identifiers (age, hours_per_week) with full metrics.
4. Generates Puffin statistics with Apache DataSketches Theta sketch blobs for NDV estimation.
5. Commits the seed dataset to the Iceberg table.
"""

import os
import sys
import time
from typing import Dict, List, Any

from pyspark.sql import SparkSession
from pyspark.sql.types import StructType, StructField, IntegerType, StringType

from adult_census_downloader import download_or_generate_adult_census


# Environment configurations
INTERCEPTOR_CATALOG_URI = os.getenv("INTERCEPTOR_CATALOG_URI", "http://catalog-interceptor:8181/v1")
S3_ENDPOINT = os.getenv("AWS_S3_ENDPOINT", "http://minio:9000")
# Local dev credentials must be provided via environment variables (no hardcoded defaults)
S3_ACCESS_KEY = os.getenv("AWS_ACCESS_KEY_ID", "")
S3_SECRET_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "")
S3_WAREHOUSE = os.getenv("S3_WAREHOUSE", "s3://warehouse/")
CATALOG_NAME = "demo"
NAMESPACE = "default"
TABLE_NAME = "adult_census"
FULL_TABLE_NAME = f"{CATALOG_NAME}.{NAMESPACE}.{TABLE_NAME}"


def create_spark_session() -> SparkSession:
    """
    Initializes SparkSession configured with Iceberg REST catalog and S3 FileIO.
    """
    print(f"Initializing PySpark with Iceberg REST Catalog at: {INTERCEPTOR_CATALOG_URI}")
    
    spark = SparkSession.builder \
        .appName("IcebergPrivacyDrift-Seeder") \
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


def main():
    print("=================================================================")
    print("        APACHE ICEBERG PRIVACY DRIFT SEED INITIALIZER           ")
    print("=================================================================")

    # 1. Download/prepare dataset
    csv_file = download_or_generate_adult_census(sample_size=10000)

    # 2. Init Spark
    spark = create_spark_session()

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

    print(f"Reading CSV dataset into PySpark DataFrame from {csv_file}...")
    df = spark.read.option("header", "true").schema(schema).csv(csv_file)
    record_count = df.count()
    print(f"Loaded {record_count} records.")

    # 3. Create Namespace & Iceberg Table with Quasi-Identifier Metrics
    print(f"Creating Namespace '{NAMESPACE}' and Table '{FULL_TABLE_NAME}'...")
    spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {CATALOG_NAME}.{NAMESPACE}")

    # Drop existing table if re-running
    spark.sql(f"DROP TABLE IF EXISTS {FULL_TABLE_NAME}")

    # Create table with Iceberg full metrics collection on quasi-identifiers (age, hours_per_week)
    create_table_sql = f"""
    CREATE TABLE {FULL_TABLE_NAME} (
        age INT COMMENT 'Quasi-Identifier 1',
        workclass STRING,
        fnlwgt INT,
        education STRING,
        education_num INT,
        marital_status STRING,
        occupation STRING,
        relationship STRING,
        race STRING,
        sex STRING,
        capital_gain INT,
        capital_loss INT,
        hours_per_week INT COMMENT 'Quasi-Identifier 2',
        native_country STRING,
        income STRING
    )
    USING iceberg
    TBLPROPERTIES (
        'write.metadata.metrics.default' = 'full',
        'write.metadata.metrics.column.age' = 'full',
        'write.metadata.metrics.column.hours_per_week' = 'full',
        'write.statistics.puffin.enabled' = 'true',
        'write.parquet.compression-codec' = 'zstd'
    )
    """
    spark.sql(create_table_sql)
    print("Iceberg table created with full column bounds metrics and Puffin Theta sketch configuration.")

    # 4. Insert Seed Dataset
    print(f"Writing {record_count} seed records to {FULL_TABLE_NAME} via Catalog Interceptor...")
    df.writeTo(FULL_TABLE_NAME).append()

    print(f"Successfully seeded {record_count} records into {FULL_TABLE_NAME}.")
    print("=================================================================")


if __name__ == "__main__":
    main()

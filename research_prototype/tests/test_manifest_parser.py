"""
Unit tests for ManifestParser and binary Iceberg bounds decoding.
"""

import pytest
import struct
from app.manifest_parser import (
    ManifestParser,
    ManifestWriter,
    decode_iceberg_bound,
    encode_iceberg_bound,
)


def test_iceberg_bound_encoding_decoding():
    # Int32
    enc_int = encode_iceberg_bound(42, "int")
    assert decode_iceberg_bound(enc_int, "int") == 42

    # Long64
    enc_long = encode_iceberg_bound(123456789012, "long")
    assert decode_iceberg_bound(enc_long, "long") == 123456789012

    # Float32
    enc_float = encode_iceberg_bound(3.14, "float")
    assert pytest.approx(decode_iceberg_bound(enc_float, "float"), 0.01) == 3.14

    # Double64
    enc_double = encode_iceberg_bound(2.718281828, "double")
    assert pytest.approx(decode_iceberg_bound(enc_double, "double"), 0.0001) == 2.718281828

    # String
    enc_str = encode_iceberg_bound("United-States", "string")
    assert decode_iceberg_bound(enc_str, "string") == "United-States"


def test_manifest_avro_roundtrip():
    files = [
        {
            "file_path": "s3://warehouse/part-001.parquet",
            "record_count": 1200,
            "lower_bounds": {1: 22, 2: 35},
            "upper_bounds": {1: 58, 2: 45},
        },
        {
            "file_path": "s3://warehouse/part-002.parquet",
            "record_count": 800,
            "lower_bounds": {1: 19, 2: 20},
            "upper_bounds": {1: 40, 2: 60},
        }
    ]

    manifest_bytes = ManifestWriter.build_manifest_avro(files)
    entries = ManifestParser.parse_manifest_bytes(manifest_bytes)

    assert len(entries) == 2
    assert entries[0]["record_count"] == 1200
    assert entries[0]["lower_bounds"][1] == 22
    assert entries[0]["upper_bounds"][1] == 58

    total_records, bounds = ManifestParser.aggregate_bounds(
        entries,
        {"age": 1, "hours_per_week": 2}
    )

    assert total_records == 2000
    # Global min for age: min(22, 19) = 19; max(58, 40) = 58
    assert bounds["age"] == (19.0, 58.0, 1)
    # Global min for hours: min(35, 20) = 20; max(45, 60) = 60
    assert bounds["hours_per_week"] == (20.0, 60.0, 2)


def test_manifest_list_avro_roundtrip():
    paths = ["s3://warehouse/snap-1-m0.avro", "s3://warehouse/snap-1-m1.avro"]
    ml_bytes = ManifestWriter.build_manifest_list_avro(paths)
    records = ManifestParser.parse_manifest_list_bytes(ml_bytes)

    assert len(records) == 2
    assert records[0]["manifest_path"] == paths[0]
    assert records[1]["manifest_path"] == paths[1]

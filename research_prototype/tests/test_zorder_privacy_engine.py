"""
Unit tests for the Z-order space-filling privacy engine.
Tests bit-interleaving, negative space soundness, zero false negatives,
and targeted micro-scan resolution on real Parquet files.
"""

import os
import tempfile
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from app.zorder_privacy_engine import (
    bit_interleave_2d,
    bit_interleave_nd,
    GenericDomainEncoder,
    PrivacyZBound,
    ZBoundManifest,
    ZOrderPrivacyEngine
)


def test_bit_interleaving_2d_and_nd():
    # basic 2d test
    z2d = bit_interleave_2d(0b101, 0b010, bits=4)
    # x=101 (5), y=010 (2): bits interleave y0 x0 y1 x1 y2 x2 ...
    assert z2d > 0

    # nd interleaving with 3 dimensions
    coords = [5, 2, 7]
    z_nd = bit_interleave_nd(coords, bits_per_dim=8)
    assert z_nd > 0

    # monotonicity: equal coords have equal z
    assert bit_interleave_nd([10, 20, 30], 8) == bit_interleave_nd([10, 20, 30], 8)
    # different coords produce distinct z
    assert bit_interleave_nd([10, 20, 30], 8) != bit_interleave_nd([10, 21, 30], 8)


def test_generic_domain_encoder_mixed_types():
    encoder = GenericDomainEncoder(bits_per_dim=8)
    encoder.fit_column("age", [20, 30, 40, 50, 60])
    encoder.fit_column("salary", [25000.0, 50000.0, 75000.0, 100000.0])
    encoder.fit_column("gender", ["M", "F", "M", "F"])

    row1 = {"age": 20, "salary": 25000.0, "gender": "M"}
    row2 = {"age": 60, "salary": 100000.0, "gender": "F"}

    z1 = encoder.encode_row(row1, ["age", "salary", "gender"])
    z2 = encoder.encode_row(row2, ["age", "salary", "gender"])

    assert z1 != z2
    # identical rows produce identical z
    assert z1 == encoder.encode_row(row1, ["age", "salary", "gender"])


def test_negative_space_soundness_void_gap():
    # manifest with two separated safe intervals: [100, 200] and [500, 600]
    manifest = ZBoundManifest(snapshot_id=1, k_threshold=5)
    manifest.add_interval(PrivacyZBound("f1.parquet", 100, 200, 50, is_safe=True))
    manifest.add_interval(PrivacyZBound("f2.parquet", 500, 600, 50, is_safe=True))

    # coordinate inside interval 1 -> safe
    zone, _ = manifest.classify_coordinate(150)
    assert zone == "SAFE_ZONE"

    # coordinate inside interval 2 -> safe
    zone, _ = manifest.classify_coordinate(550)
    assert zone == "SAFE_ZONE"

    # coordinate in void gap between 201 and 499 -> void
    zone, _ = manifest.classify_coordinate(350)
    assert zone == "VOID_GAP"


def test_fast_path_safe_append_and_void_rejection():
    qi_cols = ["age", "zip", "gender"]
    engine = ZOrderPrivacyEngine(qi_columns=qi_cols, k_threshold=5, bits_per_dim=10)

    base_records = [
        {"age": 30, "zip": "90210", "gender": "M"} for _ in range(10)
    ] + [
        {"age": 45, "zip": "10001", "gender": "F"} for _ in range(10)
    ]
    base_table = pa.Table.from_pylist(base_records)

    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tmp:
        file_path = tmp.name
        pq.write_table(base_table, file_path)

    try:
        engine.fit_schema(base_table)
        engine.register_file(file_path, base_table)

        # test a: append record joining the 90210 cluster with c_new = 2 (< k)
        candidate_safe = [
            {"age": 30, "zip": "90210", "gender": "M"},
            {"age": 30, "zip": "90210", "gender": "M"}
        ]
        res_safe = engine.evaluate_candidate_batch(candidate_safe)
        assert res_safe.is_compliant is True
        assert res_safe.status == "COMPLIANT"
        assert res_safe.safe_zone_matches > 0

        # test b: append novel outlier in void gap (age 99, zip 00000, c_new = 1)
        candidate_outlier = [
            {"age": 99, "zip": "00000", "gender": "O"}
        ]
        res_outlier = engine.evaluate_candidate_batch(candidate_outlier)
        assert res_outlier.is_compliant is False
        assert res_outlier.status == "PRIVACY_DRIFT_DETECTED"
        assert res_outlier.void_gap_breaches == 1
    finally:
        if os.path.exists(file_path):
            os.remove(file_path)


def test_micro_scan_boundary_resolution():
    qi_cols = ["age", "zip"]
    engine = ZOrderPrivacyEngine(qi_columns=qi_cols, k_threshold=5, bits_per_dim=10)

    # create a file with c_hist = 3 for (40, 94103) (below k=5)
    boundary_records = [{"age": 40, "zip": "94103"} for _ in range(3)]
    boundary_table = pa.Table.from_pylist(boundary_records)

    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tmp:
        file_path = tmp.name
        pq.write_table(boundary_table, file_path)

    try:
        engine.fit_schema(boundary_table)
        # register as unsafe boundary interval
        engine.register_file(file_path, boundary_table, is_safe_override=False)

        # append c_new = 2 -> total = 5 >= k: should resolve via micro-scan and admit
        cand_admit = [{"age": 40, "zip": "94103"}, {"age": 40, "zip": "94103"}]
        res_admit = engine.evaluate_candidate_batch(cand_admit, allow_micro_scans=True)
        assert res_admit.is_compliant is True
        assert res_admit.micro_scanned_classes == 1
        assert file_path in res_admit.micro_scanned_files

        # append c_new = 1 -> total = 4 < k: should fail micro-scan and reject
        cand_reject = [{"age": 40, "zip": "94103"}]
        res_reject = engine.evaluate_candidate_batch(cand_reject, allow_micro_scans=True)
        assert res_reject.is_compliant is False
        assert res_reject.status == "PRIVACY_DRIFT_DETECTED"
    finally:
        if os.path.exists(file_path):
            os.remove(file_path)

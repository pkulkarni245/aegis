"""
test_advanced_compliance.py
===========================
Unit tests for Option 1 (Fréchet-Hoeffding lower bounding),
Option 2 (Composite tuple sketching), and Hybrid Dual-Bracket Evaluation.
"""

import pytest
import datasketches
from app.advanced_drift_algorithm import (
    FrechetHoeffdingBound,
    CompositeTupleSketch,
    MarginalColumnSummary,
    AdvancedComplianceEvaluator,
)
from app.puffin_parser import PuffinWriter, PuffinParser


def test_frechet_hoeffding_lower_bound_math():
    # 2D case: N=100, C1_min=80, C2_min=70
    # Complement 1 = 20, Complement 2 = 30 -> Sum = 50 -> Lower Bound = 100 - 50 = 50
    k_low = FrechetHoeffdingBound.calculate_lower_bound(100, [80.0, 70.0])
    assert k_low == 50.0

    # Orthogonal / dispersed case: N=100, C1_min=10, C2_min=10
    # Sum complement = 90 + 90 = 180 > 100 -> Lower Bound = max(0, 100 - 180) = 0.0
    k_low_zero = FrechetHoeffdingBound.calculate_lower_bound(100, [10.0, 10.0])
    assert k_low_zero == 0.0

    # 3D case: N=1000, C1_min=900, C2_min=950, C3_min=920
    # Complements: 100 + 50 + 80 = 230 -> Lower Bound = 1000 - 230 = 770
    k_low_3d = FrechetHoeffdingBound.calculate_lower_bound(1000, [900.0, 950.0, 920.0])
    assert k_low_3d == 770.0


def test_composite_tuple_sketch_exact_distinct():
    # Generate 1000 rows across 5 distinct combinations
    # (30, 40), (31, 40), (32, 40), (33, 40), (34, 40)
    tuples = [(30 + (i % 5), 40) for i in range(1000)]
    sketch = CompositeTupleSketch.build_sketch_from_tuples(tuples)
    est = sketch.get_estimate()
    assert 4.9 <= est <= 5.1

    # Check density calculation: N=1000, M=5 -> k_avg = 200.0
    evaluator = AdvancedComplianceEvaluator(k_threshold=5.0)
    cols = [
        MarginalColumnSummary(column_id=1, column_name="age", lower_bound=30, upper_bound=34, ndv=5.0, min_bin_count=200.0),
        MarginalColumnSummary(column_id=2, column_name="hours", lower_bound=40, upper_bound=40, ndv=1.0, min_bin_count=1000.0),
    ]
    res = evaluator.evaluate(total_records=1000, columns=cols, raw_tuples=tuples, ground_truth_k=200.0)
    assert res.is_compliant_composite is True
    assert res.k_exact_avg == 200.0
    assert res.k_lower == 200.0  # 1000 - ((1000-200) + (1000-1000)) = 200.0


def test_puffin_composite_roundtrip():
    field_data = {1: [30, 31, 32], 2: [40, 40, 40]}
    raw_tuples = [(30, 40), (31, 40), (32, 40)]
    puffin_bytes = PuffinWriter.build_puffin_file(
        snapshot_id=501, field_data=field_data, composite_tuples=raw_tuples, composite_fields=[1, 2]
    )

    stats = PuffinParser.parse_puffin_full(puffin_bytes)
    assert 1 in stats["field_ndvs"]
    assert 2 in stats["field_ndvs"]
    assert stats["composite_ndv"] is not None
    assert 2.9 <= stats["composite_ndv"] <= 3.1
    assert stats["composite_sketch_bytes"] is not None


def test_adversarial_outlier_behavior():
    # 9,990 records in (30, 40), and 10 records in 10 different rare cells
    # N = 10,000. True k = 1 (singletons exist!)
    tuples = [(30, 40)] * 9990 + [(i, i * 2) for i in range(10)]
    cols = [
        MarginalColumnSummary(column_id=1, column_name="age", lower_bound=0, upper_bound=30, ndv=11.0, min_bin_count=1.0),
        MarginalColumnSummary(column_id=2, column_name="hours", lower_bound=0, upper_bound=40, ndv=11.0, min_bin_count=1.0),
    ]
    evaluator = AdvancedComplianceEvaluator(k_threshold=5.0)
    res = evaluator.evaluate(total_records=10000, columns=cols, raw_tuples=tuples, ground_truth_k=1.0)

    # Option 1: k_lower = max(0, 10000 - (9999 + 9999)) = 0.0 -> BLOCKED (Correctly avoids false negative!)
    assert res.k_lower == 0.0
    assert res.is_compliant_lower is False

    # Option 2: Active tuples = 11 -> k_exact_avg = 10000 / 11 = 909.09 (Average density)
    assert res.k_exact_avg > 900.0

    # Proof of Soundness: k_lower (0.0) <= k_actual (1.0) <= k_exact_avg (909.09)
    assert res.k_lower <= res.k_actual <= res.k_exact_avg

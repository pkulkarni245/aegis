"""
Unit tests for the MaxEnt Mondrian Privacy Drift Algorithm.
"""

import pytest
from app.drift_algorithm import MaxEntMondrianEstimator, ColumnBounds, DriftEvaluationResult


def test_column_bounds_range_span():
    col = ColumnBounds(column_id=1, column_name="age", lower_bound=20, upper_bound=40)
    assert col.range_span == 21.0
    assert col.effective_ndv == 21.0

    # With theta sketch NDV
    col_with_ndv = ColumnBounds(column_id=1, column_name="age", lower_bound=20, upper_bound=40, ndv=15.0)
    assert col_with_ndv.effective_ndv == 15.0


def test_maxent_dense_batch_passes_k_threshold():
    estimator = MaxEntMondrianEstimator(k_threshold=5.0)

    # 10,000 records clustered in age [25, 45] (NDV=20) and hours [35, 45] (NDV=10)
    cols = [
        ColumnBounds(column_id=1, column_name="age", lower_bound=25, upper_bound=45, ndv=20),
        ColumnBounds(column_id=2, column_name="hours_per_week", lower_bound=35, upper_bound=45, ndv=10),
    ]

    result = estimator.estimate_density(record_count=10000, columns=cols)
    assert result.is_compliant is True
    # Capacity = 20 * 10 = 200. Density = 10000 / 200 = 50.0
    assert result.k_estimated == 50.0
    assert result.k_threshold == 5.0
    assert result.violation_reason is None


def test_maxent_sparse_drift_violates_k_threshold():
    estimator = MaxEntMondrianEstimator(k_threshold=5.0)

    # 50 records scattered across age [18, 90] (NDV=45) and hours [1, 99] (NDV=60)
    cols = [
        ColumnBounds(column_id=1, column_name="age", lower_bound=18, upper_bound=90, ndv=45),
        ColumnBounds(column_id=2, column_name="hours_per_week", lower_bound=1, upper_bound=99, ndv=60),
    ]

    result = estimator.estimate_density(record_count=50, columns=cols)
    assert result.is_compliant is False
    # Capacity = 45 * 60 = 2700. Density = 50 / 2700 = 0.0185
    assert result.k_estimated < 1.0
    assert "Privacy Drift Violation" in result.violation_reason


def test_maxent_single_record_outlier_violates():
    estimator = MaxEntMondrianEstimator(k_threshold=5.0)
    cols = [
        ColumnBounds(column_id=1, column_name="age", lower_bound=95, upper_bound=95, ndv=1),
        ColumnBounds(column_id=2, column_name="hours_per_week", lower_bound=99, upper_bound=99, ndv=1),
    ]
    result = estimator.estimate_density(record_count=1, columns=cols)
    # 1 record in 1 cell gives k_est = 1.0, which is < 5.0 threshold
    assert result.is_compliant is False
    assert result.k_estimated == 1.0


def test_empty_or_zero_records():
    estimator = MaxEntMondrianEstimator(k_threshold=5.0)
    result = estimator.estimate_density(record_count=0, columns=[])
    assert result.is_compliant is False
    assert result.k_estimated == 0.0

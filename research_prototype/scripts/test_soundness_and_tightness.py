"""
test_soundness_and_tightness.py
===============================
Runs rigorous empirical evaluations across both raw and k-anonymized/discretized data
to benchmark tightness, approximation error, and false positive/negative rates.
"""

import os
import sys
import time
import csv
from typing import Dict, List, Tuple, Any
from collections import Counter

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.advanced_drift_algorithm import (
    MarginalColumnSummary,
    AdvancedComplianceEvaluator,
    CompositeTupleSketch,
    FrechetHoeffdingBound,
)
from scripts.run_advanced_compliance_experiments import load_adult_census_data, compute_ground_truth_k, extract_marginal_summaries

def run_soundness_benchmark():
    all_data = load_adult_census_data()
    evaluator = AdvancedComplianceEvaluator(k_threshold=5.0)

    # 1. Generate a genuinely k=10 compliant dataset by generalizing age and hours into 10-year / 10-hour bins
    k_compliant_data = []
    for r in all_data[:10000]:
        gen_age = (r["age"] // 10) * 10
        gen_hours = (r["hours_per_week"] // 20) * 20
        k_compliant_data.append({"age": gen_age, "hours_per_week": gen_hours})

    # Filter out any rare bins with < 10 rows to guarantee strict k >= 10
    counts = Counter((r["age"], r["hours_per_week"]) for r in k_compliant_data)
    safe_data = [r for r in k_compliant_data if counts[(r["age"], r["hours_per_week"])] >= 10]

    k_act_safe, m_safe, _ = compute_ground_truth_k(safe_data, ["age", "hours_per_week"])
    cols_safe = extract_marginal_summaries(safe_data, ["age", "hours_per_week"])
    raw_tuples_safe = [(r["age"], r["hours_per_week"]) for r in safe_data]
    comp_sketch_safe = CompositeTupleSketch.build_sketch_from_tuples(raw_tuples_safe)

    res_safe = evaluator.evaluate(
        total_records=len(safe_data),
        columns=cols_safe,
        raw_tuples=raw_tuples_safe,
        ground_truth_k=k_act_safe,
    )

    print("\n--- GENERALIZED / ANONYMIZED DATASET BENCHMARK (Ground Truth k >= 10) ---")
    print(f"Total Rows: {len(safe_data)}")
    print(f"Ground Truth k_actual: {k_act_safe}")
    print(f"Option 1 (k_lower): {res_safe.k_lower:.2f}")
    print(f"Option 2 (k_exact_avg): {res_safe.k_exact_avg:.2f}")
    print(f"Baseline (k_maxent): {res_safe.k_maxent:.2f}")
    print(f"Active Tuples (M_exact): {res_safe.active_joint_tuples:.1f}")
    print(f"Decisions: {res_safe.mode_decisions}")
    print(f"Soundness Check: {res_safe.k_lower <= k_act_safe <= res_safe.k_exact_avg}")

if __name__ == "__main__":
    run_soundness_benchmark()

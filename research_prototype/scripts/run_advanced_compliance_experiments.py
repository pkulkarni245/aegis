"""
run_advanced_compliance_experiments.py
======================================
Executes rigorous empirical experiments on real UCI Adult Census data (32,561 rows).
Evaluates Option 1 (Fréchet-Hoeffding), Option 2 (Composite Tuple Sketches), and Hybrid Dual-Sketches
in isolation and combined across 6 diverse Lakehouse ingestion workloads.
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
from app.puffin_parser import PuffinWriter, PuffinParser

DATA_PATH = "/tmp/adult.csv"


def load_adult_census_data(path: str = DATA_PATH) -> List[Dict[str, Any]]:
    """Loads Adult Census rows from CSV."""
    if not os.path.exists(path):
        from scripts.adult_census_downloader import download_or_generate_adult_census
        download_or_generate_adult_census(path)

    rows = []
    with open(path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for r in reader:
            try:
                rows.append({
                    "age": int(r["age"]),
                    "workclass": r["workclass"].strip(),
                    "fnlwgt": int(r["fnlwgt"]),
                    "education": r["education"].strip(),
                    "education_num": int(r["education_num"]),
                    "marital_status": r["marital_status"].strip(),
                    "occupation": r["occupation"].strip(),
                    "relationship": r["relationship"].strip(),
                    "race": r["race"].strip(),
                    "sex": r["sex"].strip(),
                    "capital_gain": int(r["capital_gain"]),
                    "capital_loss": int(r["capital_loss"]),
                    "hours_per_week": int(r["hours_per_week"]),
                    "native_country": r["native_country"].strip(),
                    "income": r["income"].strip(),
                })
            except Exception:
                continue
    return rows


def compute_ground_truth_k(rows: List[Dict[str, Any]], qi_names: List[str]) -> Tuple[int, int, Dict[Tuple, int]]:
    """Computes exact worst-case k-anonymity (min group size) via exact grouping."""
    counts = Counter()
    for r in rows:
        key = tuple(r[k] for k in qi_names)
        counts[key] += 1
    if not counts:
        return 0, 0, {}
    min_k = min(counts.values())
    unique_groups = len(counts)
    return min_k, unique_groups, dict(counts)


def extract_marginal_summaries(rows: List[Dict[str, Any]], qi_names: List[str]) -> List[MarginalColumnSummary]:
    """Builds 1D column summaries, bounds, NDVs, and minimum bin counts."""
    summaries = []
    for idx, col in enumerate(qi_names, start=1):
        vals = [r[col] for r in rows]
        val_counts = Counter(vals)
        low = min(vals) if isinstance(vals[0], (int, float)) else 0
        high = max(vals) if isinstance(vals[0], (int, float)) else len(val_counts)
        ndv = float(len(val_counts))
        min_bin = float(min(val_counts.values()))
        summaries.append(
            MarginalColumnSummary(
                column_id=idx,
                column_name=col,
                lower_bound=float(low),
                upper_bound=float(high),
                ndv=ndv,
                min_bin_count=min_bin,
                frequency_histogram=val_counts,
            )
        )
    return summaries


def run_all_experiments() -> List[Dict[str, Any]]:
    all_data = load_adult_census_data()
    print(f"Loaded {len(all_data)} authentic Adult Census records.\n")

    evaluator = AdvancedComplianceEvaluator(k_threshold=5.0)

    # Define 6 Workloads
    workloads = [
        {
            "name": "Workload 1: Full Census (3 QIs)",
            "description": "Full 32,561 records with moderate dimensional quasi-identifiers",
            "qis": ["age", "hours_per_week", "education_num"],
            "data": all_data,
        },
        {
            "name": "Workload 2: Dense Core Population Slice",
            "description": "5,000 workers aged 25-45 working 40-50 hours (High density cluster)",
            "qis": ["age", "hours_per_week"],
            "data": [r for r in all_data if 25 <= r["age"] <= 45 and 40 <= r["hours_per_week"] <= 50][:5000],
        },
        {
            "name": "Workload 3: Correlated 4-QI Batch",
            "description": "4,000 records across 4 correlated dimensions demonstrating Cartesian overestimation",
            "qis": ["age", "hours_per_week", "education_num", "capital_gain"],
            "data": all_data[:4000],
        },
        {
            "name": "Workload 4: Streaming Micro-Batch",
            "description": "100 consecutive records from streaming ingestion",
            "qis": ["age", "hours_per_week", "education_num"],
            "data": all_data[10000:10100],
        },
        {
            "name": "Workload 5: Adversarial Outlier Injection",
            "description": "3,000 dense records + 2 extreme isolated outliers (Age 88/Hours 99 & Age 90/Hours 90)",
            "qis": ["age", "hours_per_week"],
            "data": [r for r in all_data if 30 <= r["age"] <= 35 and 40 <= r["hours_per_week"] <= 42][:3000] + [
                {"age": 88, "hours_per_week": 99, "education_num": 16, "capital_gain": 99999, "occupation": "Exec", "workclass": "Private", "fnlwgt": 100, "education": "Doc", "marital_status": "M", "relationship": "H", "race": "W", "sex": "M", "capital_loss": 0, "native_country": "US", "income": ">50K"},
                {"age": 90, "hours_per_week": 90, "education_num": 4, "capital_gain": 0, "occupation": "Farm", "workclass": "Private", "fnlwgt": 100, "education": "1st", "marital_status": "M", "relationship": "H", "race": "W", "sex": "M", "capital_loss": 0, "native_country": "US", "income": "<=50K"},
            ],
        },
        {
            "name": "Workload 6: Sparse Outlier Drift Append",
            "description": "15 widely scattered outlier individuals spanning the domain boundaries",
            "qis": ["age", "hours_per_week", "education_num"],
            "data": [
                {"age": 18 + i * 5, "hours_per_week": 5 + i * 6, "education_num": (i % 16) + 1}
                for i in range(15)
            ],
        },
    ]

    results = []

    for w in workloads:
        name = w["name"]
        data = w["data"]
        qis = w["qis"]
        n = len(data)

        # 1. Ground Truth
        t0 = time.perf_counter()
        k_actual, m_actual_groups, group_dict = compute_ground_truth_k(data, qis)
        t_gt = (time.perf_counter() - t0) * 1000.0

        # 2. Extract 1D Summaries
        cols = extract_marginal_summaries(data, qis)

        # 3. Build & Parse Puffin with Composite Theta Sketch
        raw_tuples = [tuple(r[col] for col in qis) for r in data]
        field_data = {i + 1: [r[col] for r in data] for i, col in enumerate(qis)}

        t_write_start = time.perf_counter()
        puffin_bytes = PuffinWriter.build_puffin_file(
            snapshot_id=901,
            field_data=field_data,
            composite_tuples=raw_tuples,
            composite_fields=list(range(1, len(qis) + 1)),
        )
        t_write_ms = (time.perf_counter() - t_write_start) * 1000.0

        # 4. Gateway Evaluation (Sub-millisecond)
        t_eval_start = time.perf_counter()
        parsed_stats = PuffinParser.parse_puffin_full(puffin_bytes)
        eval_res = evaluator.evaluate(
            total_records=n,
            columns=cols,
            composite_sketch_bytes=parsed_stats["composite_sketch_bytes"],
            ground_truth_k=k_actual,
        )
        t_eval_ms = (time.perf_counter() - t_eval_start) * 1000.0

        # Soundness verification
        soundness = "SOUND (k_low <= k_actual)" if eval_res.k_lower <= k_actual else "UNSOUND"

        results.append({
            "name": name,
            "description": w["description"],
            "records": n,
            "dimensions": len(qis),
            "qis": qis,
            "k_actual": k_actual,
            "k_lower": eval_res.k_lower,
            "k_exact_avg": eval_res.k_exact_avg,
            "k_maxent": eval_res.k_maxent,
            "m_actual": m_actual_groups,
            "m_sketched": eval_res.active_joint_tuples,
            "m_cartesian": eval_res.cartesian_grid_capacity,
            "cartesian_overestimation": eval_res.diagnostics["cartesian_overestimation_factor"],
            "decision_opt1": eval_res.mode_decisions["option1_strict_lower_bound"],
            "decision_opt2": eval_res.mode_decisions["option2_composite_sketch"],
            "decision_maxent": eval_res.mode_decisions["baseline_cartesian_maxent"],
            "decision_hybrid": eval_res.mode_decisions["hybrid_dual_bracket"],
            "puffin_size_bytes": len(puffin_bytes),
            "writer_time_ms": round(t_write_ms, 3),
            "gateway_eval_time_ms": round(t_eval_ms, 3),
            "soundness": soundness,
        })

    return results


def print_experiment_report(results: List[Dict[str, Any]]):
    print("=" * 120)
    print("EMPIRICAL VALIDATION OF ADVANCED COMPLIANCE EXTENSIONS ON REAL UCI ADULT CENSUS DATA")
    print("=" * 120)

    header = f"{'Workload Name':<35} | {'Rows (N)':<8} | {'k_act':<6} | {'k_low':<8} | {'k_comp':<8} | {'k_maxent':<9} | {'M_exact':<8} | {'M_cart':<10} | {'Latency':<8} | {'Hybrid Action':<18}"
    print(header)
    print("-" * 120)

    for r in results:
        line = (
            f"{r['name']:<35} | "
            f"{r['records']:<8} | "
            f"{r['k_actual']:<6} | "
            f"{r['k_lower']:<8.2f} | "
            f"{r['k_exact_avg']:<8.2f} | "
            f"{r['k_maxent']:<9.2f} | "
            f"{int(r['m_sketched']):<8} | "
            f"{int(r['m_cartesian']):<10} | "
            f"{r['gateway_eval_time_ms']:<6.2f}ms | "
            f"{r['decision_hybrid']:<18}"
        )
        print(line)
    print("=" * 120)


if __name__ == "__main__":
    res = run_all_experiments()
    print_experiment_report(res)

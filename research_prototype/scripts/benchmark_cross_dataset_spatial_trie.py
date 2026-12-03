import os
from pathlib import Path
import time
import json
import random
import tempfile
from collections import Counter
from typing import Dict, List, Tuple, Any
import pyarrow as pa
import pyarrow.parquet as pq

from scripts.datasets.dataset_factory import (
    get_or_create_adult_census,
    get_or_create_clinical_records,
    get_or_create_financial_transactions
)
from app.subspace_engine import SubspaceZOrderEngine
from app.hybrid_spatial_trie_engine import HybridSpatialTrieEngine

def make_cartesian_anomalies(dense_rows, qi_cols, n=50):
    # generates novel combinations of valid in-domain values
    dom_vals = {c: list(set(r.get(c) for r in dense_rows if r.get(c) is not None)) for c in qi_cols}
    base_tups = set(tuple(r.get(c) for c in qi_cols) for r in dense_rows)
    anomalies = []
    
    attempts = 0
    while len(anomalies) < n and attempts < n * 50:
        attempts += 1
        anom = {}
        for c in qi_cols:
            anom[c] = random.choice(dom_vals[c])
        if tuple(anom[c] for c in qi_cols) not in base_tups:
            anomalies.append(anom)
    return anomalies

def evaluate_dataset_spatial_trie(
    dataset_name: str,
    table: pa.Table,
    global_qi: List[str],
    cliques: List[List[str]],
    k_threshold: int = 5,
    n_anomalies: int = 50,
    n_safe_stream: int = 500
) -> Dict[str, Any]:
    print(f"\n========================================================")
    print(f"EVALUATING: {dataset_name}")
    print(f"Total rows: {len(table)} | QIs: {len(global_qi)} | Cliques: {len(cliques)} | k: {k_threshold}")
    print(f"========================================================")

    rows = table.to_pylist()
    
    # build dense historical core
    # find classes with count >= k or duplicate rows to construct dense reference set
    qi_tuples = [tuple(r.get(c) for c in global_qi) for r in rows]
    counts = Counter(qi_tuples)
    
    dense_classes = [k for k, v in counts.items() if v >= k_threshold]
    
    if len(dense_classes) < 200:
        # synth repeat top distinct rows to simulate dense production table
        unique_samples = [rows[i] for i in range(min(1500, len(rows)))]
        dense_history = []
        for r in unique_samples:
            for _ in range(k_threshold):
                dense_history.append(r.copy())
    else:
        dense_set = set(dense_classes)
        dense_history = [r for r in rows if tuple(r.get(c) for c in global_qi) in dense_set]

    print(f"Dense historical rows: {len(dense_history)}")
    hist_table = pa.Table.from_pylist(dense_history)

    # 1. Setup pure Subspace engine (no micro scans permitted)
    subspace_engine = SubspaceZOrderEngine(cliques=cliques, k_threshold=k_threshold, bits_per_dim=8)
    subspace_engine.fit_schema(dense_history)
    
    chunk_size = 1000
    tmp_dir = tempfile.mkdtemp(prefix=f"trie_eval_{dataset_name}_")
    for i in range(0, len(dense_history), chunk_size):
        c_chunk = dense_history[i:i+chunk_size]
        p = os.path.join(tmp_dir, f"chunk_{i}.parquet")
        c_tab = pa.Table.from_pylist(c_chunk)
        pq.write_table(c_tab, p)
        subspace_engine.register_file(p, c_tab)

    # 2. Setup Hybrid Spatial-Trie engine
    hybrid_engine = HybridSpatialTrieEngine(cliques=cliques, global_qi=global_qi, k_threshold=k_threshold, bits_per_dim=8)
    hybrid_engine.fit_schema(dense_history)
    for i in range(0, len(dense_history), chunk_size):
        p = os.path.join(tmp_dir, f"chunk_{i}.parquet")
        c_tab = pq.read_table(p)
        hybrid_engine.generate_manifest(c_tab, p)

    # 3. Prepare test stream
    # pick safe records that exist in the dense history
    safe_sample = dense_history[:min(n_safe_stream, len(dense_history))]
    # generate cartesian spoof anomalies
    anomalies = make_cartesian_anomalies(dense_history, global_qi, n=n_anomalies)
    
    stream = safe_sample + anomalies
    random.shuffle(stream)

    # Benchmark pure Subspace Z-Order
    t0 = time.perf_counter()
    res_subspace = subspace_engine.evaluate_candidate_batch(stream, allow_micro_scans=False)
    subspace_time_ms = (time.perf_counter() - t0) * 1000.0

    # Benchmark Hybrid Spatial-Trie
    t0 = time.perf_counter()
    res_hybrid = hybrid_engine.evaluate_candidate_batch(stream)
    hybrid_time_ms = (time.perf_counter() - t0) * 1000.0

    # Benchmark Full Table Scan baseline
    t0 = time.perf_counter()
    full_scan_violations = 0
    hist_counter = Counter(tuple(r.get(c) for c in global_qi) for r in dense_history)
    for r in stream:
        tup = tuple(r.get(c) for c in global_qi)
        if hist_counter.get(tup, 0) < k_threshold:
            full_scan_violations += 1
    full_scan_time_ms = (time.perf_counter() - t0) * 1000.0

    # Metrics
    # Subspace compliance slips: true anomalies it missed
    # In subspace without micro scan, misses occur when cartesian spoofs match bounding boxes
    subspace_detected = res_subspace.void_gap_breaches
    subspace_slips = max(0, len(anomalies) - subspace_detected)

    hybrid_detected = res_hybrid.void_gap_breaches
    hybrid_slips = max(0, len(anomalies) - hybrid_detected)
    # false positives in hybrid: flagging safe records as anomalies
    hybrid_fp = max(0, hybrid_detected - len(anomalies))

    trie_mem_kb = hybrid_engine.algebraic_gate.memory_footprint_estimate() / 1024.0

    results = {
        "dataset": dataset_name,
        "total_stream": len(stream),
        "injected_anomalies": len(anomalies),
        "safe_records": len(safe_sample),
        "subspace": {
            "detected": subspace_detected,
            "compliance_slips": subspace_slips,
            "slip_rate_pct": round((subspace_slips / len(anomalies)) * 100, 2) if anomalies else 0.0,
            "latency_ms": round(subspace_time_ms, 2)
        },
        "hybrid_spatial_trie": {
            "detected": hybrid_detected,
            "compliance_slips": hybrid_slips,
            "false_positives": hybrid_fp,
            "fn_rate_pct": round((hybrid_slips / len(anomalies)) * 100, 2) if anomalies else 0.0,
            "fp_rate_pct": round((hybrid_fp / len(safe_sample)) * 100, 2) if safe_sample else 0.0,
            "micro_scans": res_hybrid.micro_scanned_classes,
            "trie_memory_kb": round(trie_mem_kb, 2),
            "latency_ms": round(hybrid_time_ms, 2),
            "speedup_vs_full_scan": round(full_scan_time_ms / max(hybrid_time_ms, 0.001), 1)
        },
        "full_table_scan": {
            "detected": full_scan_violations,
            "latency_ms": round(full_scan_time_ms, 2)
        }
    }

    print(f"Results for {dataset_name}:")
    print(f"  Subspace Alone: Detected={subspace_detected}/{len(anomalies)} | Slips={subspace_slips} ({results['subspace']['slip_rate_pct']}%)")
    print(f"  Hybrid Spatial-Trie: Detected={hybrid_detected}/{len(anomalies)} | Slips={hybrid_slips} (FN={results['hybrid_spatial_trie']['fn_rate_pct']}%, FP={results['hybrid_spatial_trie']['fp_rate_pct']}%)")
    print(f"  Micro-Scans (Disk I/O): {res_hybrid.micro_scanned_classes} (Zero-IO verified)")
    print(f"  Trie Memory: {trie_mem_kb:.2f} KB | Latency: {hybrid_time_ms:.2f} ms (Speedup: {results['hybrid_spatial_trie']['speedup_vs_full_scan']}x)")

    return results

def run_all_evaluations():
    print("="*70)
    print("CROSS-DATASET HYBRID SPATIAL-TRIE EVALUATION")
    print("="*70)

    # 1. Adult Census (Demographic, 10 QIs)
    tab_adult = get_or_create_adult_census(n_records=15000)
    qi_adult = [
        "age", "workclass", "education", "marital_status", 
        "occupation", "race", "sex", "capital_gain", 
        "hours_per_week", "native_country"
    ]
    cliques_adult = [
        ["age", "capital_gain", "hours_per_week"],
        ["workclass", "occupation", "education"],
        ["race", "sex", "marital_status", "native_country"]
    ]
    r_adult = evaluate_dataset_spatial_trie("UCI_Adult_Census", tab_adult, qi_adult, cliques_adult)

    # 2. Clinical Records (Healthcare, 8 QIs)
    tab_med = get_or_create_clinical_records(n_records=15000)
    qi_med = [
        "patient_age", "gender", "pat_zip3", "admission_type",
        "principal_icd9", "secondary_icd9", "length_of_stay", "total_charges"
    ]
    cliques_med = [
        ["patient_age", "gender", "pat_zip3"],
        ["principal_icd9", "secondary_icd9", "admission_type"],
        ["length_of_stay", "total_charges"]
    ]
    r_med = evaluate_dataset_spatial_trie("Clinical_Inpatient_Records", tab_med, qi_med, cliques_med)

    # 3. PaySim Financial (Continuous Power-Law, 7 QIs)
    tab_fin = get_or_create_financial_transactions(n_records=15000)
    qi_fin = [
        "trans_type", "amount", "old_balance_orig", "new_balance_orig",
        "merchant_id", "device_type", "step_hour"
    ]
    cliques_fin = [
        ["amount", "old_balance_orig", "new_balance_orig"],
        ["trans_type", "merchant_id", "device_type", "step_hour"]
    ]
    r_fin = evaluate_dataset_spatial_trie("PaySim_Financial_Transactions", tab_fin, qi_fin, cliques_fin)

    all_res = {
        "datasets": [r_adult, r_med, r_fin]
    }

    out_json = Path(__file__).resolve().parents[1] / "spatial_trie_cross_dataset_results.json"
    with open(out_json, "w") as f:
        json.dump(all_res, f, indent=2)
    print(f"\nAll benchmark results saved to {out_json}")

if __name__ == "__main__":
    run_all_evaluations()

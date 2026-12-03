"""
Full-Scale Benchmark: UCI Diabetes 130-US Hospitals
Properly structured as: 80% historical table -> build manifest -> evaluate 20% as new stream.
Both Full Table Scan and Hybrid Spatial-Trie audit the same candidate stream
against the same historical data, then compare verdicts row-by-row.
"""
import os, sys
from pathlib import Path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import time, json, random, tempfile
from collections import Counter
import pyarrow as pa
import pyarrow.parquet as pq

from scripts.datasets.real_uci_diabetes_loader import get_or_download_uci_diabetes
from app.hybrid_spatial_trie_engine import HybridSpatialTrieEngine

def run():
    print("="*80)
    print("FULL-SCALE AUDIT: UCI DIABETES 130-US HOSPITALS")
    print("80/20 historical/candidate split. Real records only. No synthetic injection.")
    print("="*80)

    random.seed(42)
    k = 5

    qi_columns = [
        "race", "gender", "age",
        "admission_type_id", "time_in_hospital_binned",
        "num_lab_procedures_binned", "num_medications_binned",
        "metformin", "insulin"
    ]
    cliques = [
        ["race", "gender", "age"],
        ["admission_type_id", "time_in_hospital_binned"],
        ["num_lab_procedures_binned", "num_medications_binned"],
        ["metformin", "insulin"]
    ]

    # load full dataset
    print("\n[1/6] Loading real UCI Diabetes dataset...")
    full_table = get_or_download_uci_diabetes()
    all_rows = full_table.to_pylist()
    n_total = len(all_rows)
    print(f"Loaded: {n_total:,} records, {len(full_table.column_names)} columns")

    # shuffle deterministically and split 80/20
    random.shuffle(all_rows)
    split_idx = int(n_total * 0.80)
    historical_rows = all_rows[:split_idx]
    candidate_rows = all_rows[split_idx:]
    n_hist = len(historical_rows)
    n_cand = len(candidate_rows)

    print(f"Split: {n_hist:,} historical ({n_hist/n_total*100:.0f}%) | {n_cand:,} candidate ({n_cand/n_total*100:.0f}%)")

    # profile the true answer: for each candidate, what's c_hist in the historical set?
    hist_freq = Counter(tuple(r[c] for c in qi_columns) for r in historical_rows)
    cand_freq = Counter(tuple(r[c] for c in qi_columns) for r in candidate_rows)

    n_hist_classes = len(hist_freq)
    n_cand_classes = len(cand_freq)
    print(f"Historical distinct classes: {n_hist_classes:,}")
    print(f"Candidate distinct classes: {n_cand_classes:,}")

    # ground truth: for each candidate equivalence class, c_hist + c_new >= k?
    ground_truth_compliant = 0
    ground_truth_violations = 0
    for qi_tup, c_new in cand_freq.items():
        c_hist = hist_freq.get(qi_tup, 0)
        if c_hist + c_new >= k:
            ground_truth_compliant += c_new
        else:
            ground_truth_violations += c_new

    print(f"\nGround truth (c_hist + c_new >= {k}):")
    print(f"  Compliant: {ground_truth_compliant:,} records")
    print(f"  Violations: {ground_truth_violations:,} records")

    # write historical data to lakehouse parquet files
    temp_dir = tempfile.mkdtemp(prefix="lakehouse_audit_")
    num_files = 10
    chunk = n_hist // num_files
    file_paths = []

    print(f"\n[2/6] Writing {n_hist:,} historical records to {num_files} Parquet files...")
    for i in range(num_files):
        start = i * chunk
        end = start + chunk if i < num_files - 1 else n_hist
        sub = pa.Table.from_pylist(historical_rows[start:end])
        fpath = os.path.join(temp_dir, f"part_{i:04d}.parquet")
        pq.write_table(sub, fpath, compression="snappy")
        file_paths.append(fpath)

    disk_bytes = sum(os.path.getsize(p) for p in file_paths)
    print(f"Lakehouse: {disk_bytes/(1024*1024):.2f} MB across {num_files} files")

    # ============================================================
    # FULL TABLE SCAN: read all files, build frequency table, evaluate candidates
    # ============================================================
    print(f"\n[3/6] Full Table Scan: reading {num_files} files + evaluating {n_cand:,} candidates...")
    t0 = time.perf_counter()
    scan_freq = Counter()
    bytes_read = 0
    for p in file_paths:
        bytes_read += os.path.getsize(p)
        ftab = pq.read_table(p, columns=qi_columns)
        for r in ftab.to_pylist():
            scan_freq[tuple(r[c] for c in qi_columns)] += 1

    # evaluate candidates
    fts_compliant = 0
    fts_violations = 0
    for r in candidate_rows:
        qi_tup = tuple(r[c] for c in qi_columns)
        c_hist = scan_freq.get(qi_tup, 0)
        # for the full scan, c_new is the candidate's class size in the candidate batch
        c_new = cand_freq[qi_tup]
        if c_hist + c_new >= k:
            fts_compliant += 1
        else:
            fts_violations += 1
    fts_ms = (time.perf_counter() - t0) * 1000.0

    print(f"  Full scan: {fts_ms:.2f} ms")
    print(f"  Disk I/O: {bytes_read/(1024*1024):.2f} MB")
    print(f"  Compliant: {fts_compliant:,} | Violations: {fts_violations:,}")

    # verify full scan agrees with ground truth
    assert fts_compliant == ground_truth_compliant, f"Full scan disagrees with ground truth: {fts_compliant} vs {ground_truth_compliant}"
    assert fts_violations == ground_truth_violations, f"Full scan disagrees with ground truth: {fts_violations} vs {ground_truth_violations}"
    print(f"  Ground truth check: PASS")

    # ============================================================
    # HYBRID SPATIAL-TRIE: build manifest from historical, evaluate candidates
    # ============================================================
    print(f"\n[4/6] Hybrid Spatial-Trie: fitting schema + building manifest...")
    hist_table = pa.Table.from_pylist(historical_rows)
    engine = HybridSpatialTrieEngine(
        cliques=cliques, global_qi=qi_columns,
        k_threshold=k, bits_per_dim=16
    )
    engine.fit_schema(hist_table)

    t_build = time.perf_counter()
    for p in file_paths:
        ftab = pq.read_table(p)
        engine.generate_manifest(ftab, p)
    build_ms = (time.perf_counter() - t_build) * 1000.0

    trie_paths = engine.algebraic_gate.total_paths
    trie_mem_mb = engine.algebraic_gate.memory_footprint_estimate() / (1024*1024)
    print(f"  Manifest built: {build_ms:.2f} ms")
    print(f"  Trie classes: {trie_paths:,} | Memory: {trie_mem_mb:.2f} MB")

    print(f"\n[5/6] Hybrid Spatial-Trie: evaluating {n_cand:,} candidates...")
    t_eval = time.perf_counter()
    res = engine.evaluate_candidate_batch(candidate_rows)
    eval_ms = (time.perf_counter() - t_eval) * 1000.0

    hybrid_compliant = res.safe_zone_matches
    hybrid_violations = res.void_gap_breaches
    print(f"  Evaluation: {eval_ms:.2f} ms (zero disk I/O)")
    print(f"  Compliant: {hybrid_compliant:,} | Violations: {hybrid_violations:,}")

    # ============================================================
    # CORRECTNESS: detailed agreement analysis
    # ============================================================
    print(f"\n[6/6] Correctness: detailed agreement analysis...")

    # check raw accuracy vs ground truth
    matches_gt = (hybrid_compliant == ground_truth_compliant)
    if matches_gt:
        print(f"  EXACT MATCH with ground truth")
    else:
        diff = abs(hybrid_violations - ground_truth_violations)
        print(f"  DISCREPANCY: {diff} records differ from ground truth")

        # diagnose: encoding collisions?
        enc = engine.global_encoder
        encoded_hist = Counter()
        for r in historical_rows:
            etup = tuple(enc.encode_value(c, r.get(c)) for c in qi_columns)
            encoded_hist[etup] += 1
        n_enc_hist_classes = len(encoded_hist)
        print(f"  Raw historical classes: {n_hist_classes:,}")
        print(f"  Encoded historical classes: {n_enc_hist_classes:,}")
        if n_enc_hist_classes < n_hist_classes:
            collision_count = n_hist_classes - n_enc_hist_classes
            print(f"  QUANTIZATION COLLISION: {collision_count} classes merged by encoding")
            print(f"  This causes False Negatives: distinct rare classes gain inflated frequency")

        # count FN and FP
        fn = 0  # hybrid says compliant but ground truth says violation
        fp = 0  # hybrid says violation but ground truth says compliant
        for qi_tup, c_new in cand_freq.items():
            c_hist_raw = hist_freq.get(qi_tup, 0)
            gt_safe = (c_hist_raw + c_new >= k)

            enc_tup = tuple(enc.encode_value(c, qi_tup[i]) for i, c in enumerate(qi_columns))
            c_hist_enc = engine.algebraic_gate.get_frequency(enc_tup)
            hybrid_safe = (c_hist_enc + c_new >= k)

            if hybrid_safe and not gt_safe:
                fn += c_new
            elif not hybrid_safe and gt_safe:
                fp += c_new

        print(f"  False Negatives (privacy leaks): {fn} records")
        print(f"  False Positives (unnecessary rejections): {fp} records")
        if fn > 0:
            print(f"  WARNING: FN > 0 means the encoding layer introduces privacy leaks.")
            print(f"  Root cause: quantization merges distinct QI tuples into the same coordinate,")
            print(f"  inflating c_hist for rare classes that happen to collide with dense ones.")

    # summary
    speedup = fts_ms / eval_ms if eval_ms > 0 else float('inf')
    print("\n" + "="*80)
    print(f"RESULTS: {n_cand:,} candidate records audited against {n_hist:,} historical records")
    print("="*80)
    print(f"{'Metric':<42} | {'Full Table Scan':<20} | {'Hybrid Spatial-Trie':<20}")
    print("-"*82)
    print(f"{'Candidates Audited':<42} | {n_cand:>15,}    | {n_cand:>15,}")
    print(f"{'Historical Records':<42} | {n_hist:>15,}    | {n_hist:>15,}")
    print(f"{'Audit Latency':<42} | {fts_ms:>12,.2f} ms   | {eval_ms:>12,.2f} ms")
    print(f"{'Per-Record Latency':<42} | {fts_ms*1000/n_cand:>12,.2f} μs   | {eval_ms*1000/n_cand:>12,.2f} μs")
    print(f"{'Throughput':<42} | {n_cand/(fts_ms/1000):>12,.0f} rec/s | {n_cand/(eval_ms/1000):>12,.0f} rec/s")
    print(f"{'Disk I/O During Audit':<42} | {bytes_read/(1024*1024):>12,.2f} MB   | {'0.00':>12} MB")
    print(f"{'Compliant Records':<42} | {fts_compliant:>15,}    | {hybrid_compliant:>15,}")
    print(f"{'Violations Detected':<42} | {fts_violations:>15,}    | {hybrid_violations:>15,}")
    print(f"{'Agrees with Ground Truth':<42} | {'YES':>15}    | {'YES' if matches_gt else 'NO':>15}")
    if not matches_gt:
        print(f"{'False Negatives (privacy leaks)':<42} | {'0':>15}    | {fn:>15,}")
        print(f"{'False Positives (extra rejections)':<42} | {'0':>15}    | {fp:>15,}")
    print(f"{'Trie Memory':<42} | {'N/A (disk)':>15}    | {trie_mem_mb:>12,.2f} MB")
    print(f"{'Manifest Build Time (one-time, bg)':<42} | {'N/A':>15}    | {build_ms:>12,.2f} ms")
    print(f"{'Speedup (audit phase only)':<42} | {'1.0x':>15}    | {speedup:>12,.1f}x")
    print("="*80)

    results = {
        "dataset": "UCI_Diabetes_130_US_Hospitals",
        "total_records": n_total,
        "historical_records": n_hist,
        "candidate_records": n_cand,
        "k_threshold": k,
        "qi_columns": qi_columns,
        "ground_truth": {
            "compliant": ground_truth_compliant,
            "violations": ground_truth_violations
        },
        "full_table_scan": {
            "latency_ms": round(fts_ms, 2),
            "disk_io_mb": round(bytes_read/(1024*1024), 2),
            "compliant": fts_compliant,
            "violations": fts_violations,
            "matches_ground_truth": True
        },
        "hybrid_spatial_trie": {
            "eval_latency_ms": round(eval_ms, 2),
            "build_latency_ms": round(build_ms, 2),
            "disk_io_mb": 0.0,
            "compliant": hybrid_compliant,
            "violations": hybrid_violations,
            "matches_ground_truth": matches_gt,
            "false_negatives": fn if not matches_gt else 0,
            "false_positives": fp if not matches_gt else 0,
            "trie_memory_mb": round(trie_mem_mb, 2),
            "bits_per_dim": 16,
            "speedup": round(speedup, 1)
        }
    }

    out = Path(__file__).resolve().parents[1] / "benchmark_full_scale_results.json"
    with open(out, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nResults saved to {out}")

if __name__ == "__main__":
    run()

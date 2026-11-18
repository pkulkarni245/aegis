#!/usr/bin/env python3
import sys
import os
import time
import random
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app.zorder_privacy_engine import ZOrderPrivacyEngine
from app.subspace_engine import SubspaceZOrderEngine
from scripts.datasets.dataset_factory import get_or_create_adult_census, get_or_create_clinical_records

def generate_anomalies(base_records, qi_cols, num_anomalies=50):
    """ injects high-dimensional synthetic anomalies (unique combinations) into the stream.
        Must be IN-DOMAIN to avoid the out-of-domain filter catching them trivially.
    """
    anomalies = []
    # get valid domain values
    domain_vals = {col: list(set(r.get(col) for r in base_records if r.get(col) is not None)) for col in qi_cols}
    
    for _ in range(num_anomalies):
        anomaly = {}
        for col in qi_cols:
            # pick random in-domain values to create a highly unlikely novel combination
            anomaly[col] = random.choice(domain_vals[col])
        anomalies.append(anomaly)
    return anomalies

def run_benchmark():
    print("="*60)
    print(" SUBSPACE PROJECTION BENCHMARK (CURSE OF DIMENSIONALITY) ")
    print("="*60)

    # 1. Benchmark on Demographic Dataset (High Dimensionality: 11 QIs)
    print("\n[Dataset 1] Adult Census (11-Dimensional QIs)")
    table = get_or_create_adult_census(n_records=20000)
    records = table.to_pylist()
    
    historical_data = records[:18000]
    stream_data = records[18000:]
    
    qi_columns = [
        "age", "workclass", "education", "marital_status", 
        "occupation", "race", "sex", "capital_gain", 
        "hours_per_week", "native_country"
    ]
    
    # Make the data perfectly dense (k=5) to eliminate natural singletons
    # so we can strictly measure bounding-box False Positives.
    dense_historical_data = []
    for r in historical_data[:3000]:
        for _ in range(5):
            dense_historical_data.append(r.copy())
            
    # Stream contains 2000 safe dense records
    stream_safe = []
    for r in stream_data[:2000]:
        for _ in range(5):
            stream_safe.append(r.copy())
    
    anomalies = generate_anomalies(historical_data, qi_columns, num_anomalies=50)
    
    # We only want to test the anomalies and ONE of each safe stream record
    stream_test = stream_data[:2000] + anomalies
    random.shuffle(stream_test)

    # Evaluate Global Z-Order
    print("\n--- Model A: Global Z-Order Engine (11D) ---")
    global_engine = ZOrderPrivacyEngine(qi_columns=qi_columns, k_threshold=5, bits_per_dim=8)
    global_engine.fit_schema(dense_historical_data)
    
    chunk_size = 50
    for i in range(0, len(dense_historical_data), chunk_size):
        chunk = dense_historical_data[i:i+chunk_size]
        import pyarrow as pa
        import pyarrow.parquet as pq
        c_table = pa.Table.from_pylist(chunk)
        path = f"/tmp/adult_chunk_global_{i}.parquet"
        pq.write_table(c_table, path)
        global_engine.register_file(path, c_table)

    res_global = global_engine.evaluate_candidate_batch(stream_test, allow_micro_scans=True)
    
    # Evaluate Subspace Z-Order
    print("\n--- Model B: Sub-Space Z-Order Engine (3 Cliques) ---")
    cliques = [
        ["age", "capital_gain", "hours_per_week"],           # financial/age clique
        ["workclass", "occupation", "education"],            # career clique
        ["race", "sex", "marital_status", "native_country"]  # demographic clique
    ]
    subspace_engine = SubspaceZOrderEngine(cliques=cliques, k_threshold=5, bits_per_dim=8)
    subspace_engine.fit_schema(dense_historical_data)
    
    chunk_size = 50
    for i in range(0, len(dense_historical_data), chunk_size):
        chunk = dense_historical_data[i:i+chunk_size]
        c_table = pa.Table.from_pylist(chunk)
        path = f"/tmp/adult_chunk_subspace_{i}.parquet"
        pq.write_table(c_table, path)
        subspace_engine.register_file(path, c_table)

    res_subspace = subspace_engine.evaluate_candidate_batch(stream_test, allow_micro_scans=True)

    print(f"\nRESULTS FOR ADULT CENSUS:")
    print(f"Total Stream Records: {len(stream_test)}")
    print(f"True Anomalies Injected: {len(anomalies)}")
    print(f"\nGlobal Z-Order (11D):")
    print(f"  - Detected Anomalies/Void Breaches (True Positives): {res_global.void_gap_breaches}")
    print(f"  - Gate False Positives (Micro-Scans Triggered): {res_global.micro_scanned_classes}")
    print(f"  - Latency: {res_global.latency_ms} ms")
    
    print(f"\nSub-Space Z-Order (Intersection of 3 Cliques):")
    print(f"  - Detected Anomalies/Void Breaches (True Positives): {res_subspace.void_gap_breaches}")
    print(f"  - Gate False Positives (Micro-Scans Triggered): {res_subspace.micro_scanned_classes}")
    
    overhead_global = res_global.micro_scanned_classes
    overhead_subspace = res_subspace.micro_scanned_classes
    reduction = 0.0
    if overhead_global > 0:
        reduction = (overhead_global - overhead_subspace) / overhead_global * 100
        
    print(f"  - Micro-Scan Overhead Reduction: {round(reduction, 2)}%")
    print(f"  - Latency: {res_subspace.latency_ms} ms")
    
if __name__ == "__main__":
    run_benchmark()

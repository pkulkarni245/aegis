import pytest
import pyarrow as pa
from app.hybrid_spatial_trie_engine import HybridSpatialTrieEngine

def test_hybrid_spatial_trie_end_to_end():
    # 4 quasi identifiers split into 2 cliques
    global_qi = ["age", "zip", "income", "job"]
    cliques = [["age", "zip"], ["income", "job"]]
    
    engine = HybridSpatialTrieEngine(cliques=cliques, global_qi=global_qi, k_threshold=3, bits_per_dim=8)
    
    # build dense synthetic historical data meeting k=3
    history = []
    base_rows = [
        {"age": 25, "zip": "90210", "income": 50000.0, "job": "engineer"},
        {"age": 30, "zip": "90211", "income": 60000.0, "job": "teacher"},
        {"age": 45, "zip": "90212", "income": 95000.0, "job": "doctor"},
    ]
    for r in base_rows:
        for _ in range(4): # frequency 4 >= 3
            history.append(r.copy())
            
    t = pa.Table.from_pylist(history)
    engine.fit_schema(t)
    engine.generate_manifest(t, "/tmp/mock_history.parquet")
    
    # test 1: safe stream row from existing distribution
    safe_batch = [
        {"age": 25, "zip": "90210", "income": 50000.0, "job": "engineer"}
    ]
    res_safe = engine.evaluate_candidate_batch(safe_batch)
    assert res_safe.is_compliant is True
    assert res_safe.safe_zone_matches == 1
    assert res_safe.void_gap_breaches == 0
    assert res_safe.micro_scanned_classes == 0 # 0 disk IO
    
    # test 2: numeric outlier rejected by spatial gate
    spatial_outlier_batch = [
        {"age": 99, "zip": "90210", "income": 500000.0, "job": "engineer"}
    ]
    res_outlier = engine.evaluate_candidate_batch(spatial_outlier_batch)
    assert res_outlier.is_compliant is False
    assert res_outlier.void_gap_breaches == 1
    assert res_outlier.micro_scanned_classes == 0
    assert "SPATIAL_GATE" in res_outlier.violations[0]["reason"]
    
    # test 3: cartesian spoof (valid age/zip from row 0, valid income/job from row 2)
    # spatial gate would see valid projections, algebraic gate must catch this
    cartesian_spoof_batch = [
        {"age": 25, "zip": "90210", "income": 95000.0, "job": "doctor"}
    ]
    res_spoof = engine.evaluate_candidate_batch(cartesian_spoof_batch)
    assert res_spoof.is_compliant is False
    assert res_spoof.void_gap_breaches == 1
    assert res_spoof.micro_scanned_classes == 0
    assert "ALGEBRAIC_GATE" in res_spoof.violations[0]["reason"]

def test_cross_partition_accumulation():
    # tests that frequencies accumulate across multiple parquet files (k=5)
    global_qi = ["age", "zip"]
    cliques = [["age", "zip"]]
    engine = HybridSpatialTrieEngine(cliques=cliques, global_qi=global_qi, k_threshold=5, bits_per_dim=8)
    
    # file 1 has count 2 for row (40, "90210")
    f1_rows = [{"age": 40, "zip": "90210"} for _ in range(2)]
    # file 2 has count 2 for row (40, "90210")
    f2_rows = [{"age": 40, "zip": "90210"} for _ in range(2)]
    
    schema_tab = pa.Table.from_pylist(f1_rows + f2_rows)
    engine.fit_schema(schema_tab)
    
    t1 = pa.Table.from_pylist(f1_rows)
    t2 = pa.Table.from_pylist(f2_rows)
    engine.generate_manifest(t1, "/tmp/p1.parquet")
    engine.generate_manifest(t2, "/tmp/p2.parquet")
    
    # candidate stream brings 1 row: c_total = 2 + 2 + 1 = 5 >= 5 -> Compliant!
    stream_batch = [{"age": 40, "zip": "90210"}]
    res = engine.evaluate_candidate_batch(stream_batch)
    assert res.is_compliant is True
    assert res.safe_zone_matches == 1
    assert res.void_gap_breaches == 0

def test_underflow_rejection():
    global_qi = ["age", "income"]
    cliques = [["age", "income"]]
    engine = HybridSpatialTrieEngine(cliques=cliques, global_qi=global_qi, k_threshold=3, bits_per_dim=8)
    
    base_rows = [{"age": 20, "income": 30000.0} for _ in range(5)]
    t = pa.Table.from_pylist(base_rows)
    engine.fit_schema(t)
    engine.generate_manifest(t, "/tmp/underflow_base.parquet")
    
    # underflow outlier: age = 5 < min(20)
    stream_batch = [{"age": 5, "income": 30000.0}]
    res = engine.evaluate_candidate_batch(stream_batch)
    assert res.is_compliant is False
    assert res.void_gap_breaches == 1
    assert "SPATIAL_GATE" in res.violations[0]["reason"]


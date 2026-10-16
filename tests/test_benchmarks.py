"""Tests for Aegis Benchmark Protocol runner and report output (Task T24).

Verifies AEG-PERF-001..007, AEG-MEM-001..002, and spec Section 10.4.
"""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.run_protocol import run_benchmark_protocol


def test_benchmark_protocol_execution_and_report_schema(tmp_path: Path) -> None:
    """Verify that run_benchmark_protocol produces a valid report per Section 10.4."""
    out_file = tmp_path / "benchmark_test_report.json"
    report = run_benchmark_protocol(quick=True, synthetic_only=True, output_path=str(out_file))

    # 1. Output file written
    assert out_file.exists()
    file_data = json.loads(out_file.read_text(encoding="utf-8"))
    assert file_data["protocol_version"] == "1.0"

    # 2. System metadata populated
    sys_meta = report["system"]
    assert "cpu_model" in sys_meta
    assert "cpu_cores" in sys_meta
    assert sys_meta["cpu_cores"] >= 1
    assert "ram_total_gb" in sys_meta
    assert "pyarrow_version" in sys_meta
    assert "duckdb_version" in sys_meta

    # 3. Datasets populated
    datasets = report["datasets"]
    assert len(datasets) >= 3
    for ds_name, ds_info in datasets.items():
        assert ds_info["rows_count"] > 0
        assert ds_info["d_dimensions"] >= 2

        # Performance metrics
        perf = ds_info["performance"]
        assert "throughput_rows_per_s" in perf
        assert perf["throughput_rows_per_s"] > 0
        assert "latency_p50_ms" in perf
        assert "latency_p99_ms" in perf
        assert perf["latency_p99_ms"] >= perf["latency_p50_ms"]
        assert "build_time_seconds" in perf
        assert "classes_count" in perf

        # Baselines per AEG-PERF-007
        baselines = ds_info["baselines"]
        assert "duckdb_full_scan_seconds" in baselines
        assert "duckdb_materialized_lookup_seconds" in baselines
        assert "hashed_baseline_build_seconds" in baselines
        assert "hashed_baseline_memory_bytes" in baselines
        assert "python_prototype_throughput_rows_per_s" in baselines
        assert "stage2_without_stage1_throughput_rows_per_s" in baselines

        # Memory model per AEG-MEM-001..002
        mem = ds_info["memory_model"]
        assert "M_total_bytes" in mem
        assert "terms" in mem
        terms = mem["terms"]
        assert "stage2_trie_bytes" in terms
        assert "entity_pairs_bytes" in terms
        assert "dictionaries_bytes" in terms
        assert "quarantine_map_bytes" in terms
        assert "stage1_boxes_bytes" in terms
        assert "bytes_per_class" in mem

        # Invariants (zero historical files read, zero FN, zero FP)
        invariants = ds_info["invariants"]
        assert invariants["false_negative_rate"] == 0.0
        assert invariants["false_positive_rate"] == 0.0
        assert invariants["historical_data_files_read_bytes"] == 0

    # 4. Target assessment
    targets = report["target_assessment"]
    assert any("AEG-PERF-001" in k for k in targets)
    assert any("AEG-PERF-002" in k for k in targets)
    assert any("AEG-PERF-003" in k for k in targets)
    assert any("AEG-PERF-005" in k for k in targets)
    assert any("AEG-MEM-001" in k for k in targets)

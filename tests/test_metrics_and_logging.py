"""Tests for Aegis Observability: Metrics and Logging.

Covers AEG-OBS-001..004, AEG-SPA-010, LLR-MET-001..002, LLR-LOG-001..002.
"""

from __future__ import annotations

import io
import logging
import re
from pathlib import Path

import pyarrow as pa
import pytest
from aegis.adapters.memory import MemoryAdapter
from aegis.gate import AegisGate
from aegis.logging import configure_logging, format_log_kv
from aegis.metrics import (
    HISTOGRAM_BUCKETS,
    AegisMetricsCollector,
    register_collector,
    unregister_collector,
)
from aegis.policy import Policy
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, HistogramMetricFamily


@pytest.fixture
def mock_gate(tmp_path: Path) -> AegisGate:
    """Fixture providing an open AegisGate on MemoryAdapter."""
    schema = pa.schema(
        [
            ("patient_token", pa.string()),
            ("zip_code", pa.int64()),
            ("age", pa.int64()),
            ("diagnosis", pa.string()),
        ]
    )
    policy_dict = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "SHADOW",
        "k": 3,
        "subject_model": "EVENT",
        "integration_mode": "SDK",
        "table": {"adapter": "memory", "name": "clinical_encounters"},
        "identifiers": [
            {"column": "patient_token", "form": "KEYED_TOKEN"},
        ],
        "operational_columns": [],
        "sensitive_columns": ["diagnosis"],
        "quasi_identifiers": [
            {"column": "zip_code", "type": "integer"},
            {"column": "age", "type": "integer"},
        ],
        "stage1": {
            "enabled": True,
            "cliques": [["age", "zip_code"]],
        },
        "event_attestation": {
            "attested_by": "steward_1",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Test setup",
        },
    }
    policy = Policy.load(policy_dict)
    adapter = MemoryAdapter(schema=schema)
    gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=tmp_path / "spool")
    gate.open()
    return gate


# ---------------------------------------------------------------------------
# 1. Metric Names and Types (AEG-OBS-001, LLR-MET-001, LLR-MET-002)
# ---------------------------------------------------------------------------


def test_metric_names_and_types(mock_gate: AegisGate) -> None:
    """Verify all 16 metrics required by AEG-OBS-001 are present with correct types and labels."""
    schema = mock_gate.adapter.describe_schema()
    batch = pa.RecordBatch.from_pylist(
        [
            {"patient_token": "T1", "zip_code": 2138, "age": 30, "diagnosis": "A"},
            {"patient_token": "T2", "zip_code": 2138, "age": 30, "diagnosis": "B"},
            {"patient_token": "T3", "zip_code": 2138, "age": 30, "diagnosis": "C"},
        ],
        schema=schema,
    )
    mock_gate.admit(batch, "obs_batch_1")

    collector = AegisMetricsCollector(mock_gate)
    metrics_list = list(collector.collect())
    metric_map = {
        (
            f"{m.name}_total"
            if isinstance(m, CounterMetricFamily) and not m.name.endswith("_total")
            else m.name
        ): m
        for m in metrics_list
    }

    expected_metrics = {
        "aegis_rows_evaluated_total": CounterMetricFamily,
        "aegis_rows_admitted_total": CounterMetricFamily,
        "aegis_rows_quarantined_total": CounterMetricFamily,
        "aegis_rows_spooled_total": CounterMetricFamily,
        "aegis_batches_refused_total": CounterMetricFamily,
        "aegis_batch_evaluation_seconds": HistogramMetricFamily,
        "aegis_trie_classes": GaugeMetricFamily,
        "aegis_trie_memory_bytes": GaugeMetricFamily,
        "aegis_trie_watermark_lag_seconds": GaugeMetricFamily,
        "aegis_snapshot_age_seconds": GaugeMetricFamily,
        "aegis_spool_batches": GaugeMetricFamily,
        "aegis_quarantine_open_rows": GaugeMetricFamily,
        "aegis_reconciler_released_total": CounterMetricFamily,
        "aegis_stage1_knockout_ratio": GaugeMetricFamily,
        "aegis_degraded_mode": GaugeMetricFamily,
        "aegis_cross_check_failures_total": CounterMetricFamily,
    }

    allowed_label_names = {"table", "policy_version", "clique", "reason", "error", "le"}

    for name, expected_cls in expected_metrics.items():
        assert name in metric_map, f"Missing required metric: {name}"
        metric = metric_map[name]
        assert isinstance(metric, expected_cls), (
            f"Metric {name} is of type {type(metric)}, expected {expected_cls}"
        )

        # Label constraints per AEG-OBS-003
        for sample in metric.samples:
            for lbl_name in sample.labels:
                assert lbl_name in allowed_label_names, (
                    f"Forbidden label '{lbl_name}' on metric {name} (AEG-OBS-003)"
                )

    # Verify histogram buckets match LLR-MET-001 (16 fixed buckets + Inf)
    hist_metric = metric_map["aegis_batch_evaluation_seconds"]
    hist_samples = [s for s in hist_metric.samples if s.name.endswith("_bucket")]
    assert len(hist_samples) == len(HISTOGRAM_BUCKETS) + 1  # 16 buckets + Inf


def test_prometheus_exposition_and_registry(mock_gate: AegisGate) -> None:
    """Verify Prometheus scrape format output and registry lifecycle."""
    registry = CollectorRegistry()
    collector = register_collector(mock_gate, registry=registry)

    output = generate_latest(registry).decode("utf-8")
    assert "# HELP aegis_rows_evaluated_total" in output
    assert "# TYPE aegis_rows_evaluated_total counter" in output
    assert 'table="clinical_encounters"' in output
    assert 'policy_version="1.0.0"' in output

    unregister_collector(collector, registry=registry)
    output_after = generate_latest(registry).decode("utf-8")
    assert "aegis_rows_evaluated_total" not in output_after


# ---------------------------------------------------------------------------
# 2. Log Format Conformance (LLR-LOG-001, Section 9.2)
# ---------------------------------------------------------------------------


def test_log_formatter_warn_and_kv_pairs() -> None:
    """Verify logger renders WARNING as WARN and formats space-separated key=value pairs."""
    stream = io.StringIO()
    handler = configure_logging(level=logging.DEBUG, stream=stream, logger_name="aegis.test_log")
    test_logger = logging.getLogger("aegis.test_log")

    test_logger.info(
        format_log_kv(table="clinical_encounters", batch_id="000042", rows=1000, admitted=998)
    )
    test_logger.warning(
        format_log_kv(
            table="clinical_encounters", batch_id="000043", quarantined=1, reason="BELOW_K"
        )
    )
    test_logger.error(
        format_log_kv(
            table="clinical_encounters", batch_id="000044", refused="ScrubVerificationError"
        )
    )

    lines = [line.strip() for line in stream.getvalue().strip().split("\n") if line.strip()]
    assert len(lines) == 3

    # Regex verifying: [%(levelname)s] YYYY-MM-DD HH:MM:SS key=value...
    pattern = re.compile(
        r"^\[(INFO|WARN|ERROR)\] \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} table=clinical_encounters .*"
    )
    for line in lines:
        assert pattern.match(line), f"Log line does not match format: {line}"

    # Verify WARNING is rendered as [WARN] (NOT [WARNING])
    assert "[WARN]" in lines[1]
    assert "[WARNING]" not in lines[1]

    # Clean up handler
    test_logger.removeHandler(handler)


# ---------------------------------------------------------------------------
# 3. Leak Prevention across Scenarios (LLR-LOG-002, AEG-OBS-003)
# ---------------------------------------------------------------------------


def test_leak_prevention_across_scenarios(
    mock_gate: AegisGate, caplog: pytest.LogCaptureFixture
) -> None:
    """Assert no fixture QI or identifier literal appears in logs or metric label values."""
    caplog.set_level(logging.DEBUG, logger="aegis")
    schema = mock_gate.adapter.describe_schema()

    # Ingest rows with specific sensitive literals
    sensitive_zips = [21388, 90210]
    sensitive_diagnoses = ["RareDiseaseX", "CardiomyopathyY"]
    sensitive_tokens = ["patient_token_abc_123", "patient_token_xyz_789"]

    batch = pa.RecordBatch.from_pylist(
        [
            {
                "patient_token": sensitive_tokens[0],
                "zip_code": sensitive_zips[0],
                "age": 42,
                "diagnosis": sensitive_diagnoses[0],
            },
            {
                "patient_token": sensitive_tokens[1],
                "zip_code": sensitive_zips[1],
                "age": 55,
                "diagnosis": sensitive_diagnoses[1],
            },
        ],
        schema=schema,
    )

    mock_gate.admit(batch, "leak_test_batch")

    all_forbidden = [str(z) for z in sensitive_zips] + sensitive_diagnoses + sensitive_tokens

    # 1. Assert no forbidden literal appears in any logged message
    for record in caplog.records:
        msg = record.getMessage()
        for forbidden in all_forbidden:
            assert forbidden not in msg, (
                f"QI/PII leak detected in log message '{msg}' containing '{forbidden}'"
            )

    # 2. Assert no forbidden literal appears in metric labels
    collector = AegisMetricsCollector(mock_gate)
    for metric in collector.collect():
        for sample in metric.samples:
            for lbl_k, lbl_v in sample.labels.items():
                for forbidden in all_forbidden:
                    assert forbidden not in lbl_k, f"Leak in metric label key: {lbl_k}"
                    assert forbidden not in lbl_v, f"Leak in metric label value: {lbl_v}"

    # 3. Assert no forbidden literal in flat dict returned by gate.get_metrics()
    flat_metrics = mock_gate.get_metrics()
    for metric_key in flat_metrics:
        for forbidden in all_forbidden:
            assert forbidden not in metric_key, f"Leak in gate.get_metrics() key: {metric_key}"

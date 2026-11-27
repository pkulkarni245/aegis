"""Prometheus metrics collector and exporter integration for Aegis.

Implements AEG-OBS-001, AEG-OBS-003, and LLR-MET-002.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Iterable, Optional

from prometheus_client import REGISTRY, CollectorRegistry
from prometheus_client.core import (
    CounterMetricFamily,
    GaugeMetricFamily,
    HistogramMetricFamily,
    Metric,
)

if TYPE_CHECKING:
    from aegis.gate import AegisGate

logger = logging.getLogger("aegis.metrics")

HISTOGRAM_BUCKETS = [
    0.0001,
    0.00025,
    0.0005,
    0.001,
    0.0025,
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
]

ALL_REASONS = [
    "BELOW_K",
    "MISSING_ANCHOR",
    "INVALID_VALUE",
    "OUT_OF_DOMAIN",
    "PROVENANCE",
    "BURST",
    "ALL_OR_NOTHING",
    "MEMORY_PRESSURE",
    "DEGRADED_MODE",
    "INDEX_INCONSISTENCY",
    "ENGINE_FAULT",
]


class AegisMetricsCollector:
    """Custom Prometheus collector reading AegisGate and Engine metrics (LLR-MET-002).

    Metric labels are strictly limited per AEG-OBS-003 to:
    table, policy_version, clique, reason, and error.
    """

    def __init__(self, gate: AegisGate) -> None:
        self.gate = gate

    def collect(self) -> Iterable[Metric]:
        """Collect and yield all AEG-OBS-001 Prometheus metrics."""
        m = self.gate.get_metrics()
        table = self.gate.policy.table_name
        version = self.gate.policy.policy_version
        base_labels = [table, version]

        # 1. aegis_rows_evaluated_total (counter)
        c_eval = CounterMetricFamily(
            "aegis_rows_evaluated_total",
            "Total number of candidate rows evaluated",
            labels=["table", "policy_version"],
        )
        c_eval.add_metric(base_labels, m.get("aegis_rows_evaluated_total", 0.0))
        yield c_eval

        # 2. aegis_rows_admitted_total (counter)
        c_adm = CounterMetricFamily(
            "aegis_rows_admitted_total",
            "Total number of rows admitted to storage",
            labels=["table", "policy_version"],
        )
        c_adm.add_metric(base_labels, m.get("aegis_rows_admitted_total", 0.0))
        yield c_adm

        # 3. aegis_rows_quarantined_total{reason} (counter)
        c_qua = CounterMetricFamily(
            "aegis_rows_quarantined_total",
            "Total number of rows diverted to quarantine by reason code",
            labels=["table", "policy_version", "reason"],
        )
        # Check reasons recorded on gate
        reasons_found = set()
        for r_name, r_cnt in getattr(self.gate, "_quarantined_by_reason", {}).items():
            reasons_found.add(r_name)
            c_qua.add_metric([table, version, r_name], float(r_cnt))
        # Ensure default BELOW_K is present if nothing else recorded
        if not reasons_found:
            below_k = m.get("aegis_rows_quarantined_total", 0.0)
            c_qua.add_metric([table, version, "BELOW_K"], below_k)
        yield c_qua

        # 4. aegis_rows_spooled_total{reason} (counter)
        c_spool = CounterMetricFamily(
            "aegis_rows_spooled_total",
            "Total number of rows diverted to emergency spool",
            labels=["table", "policy_version", "reason"],
        )
        spool_reasons = getattr(self.gate, "_spooled_by_reason", {})
        if spool_reasons:
            for s_name, s_cnt in spool_reasons.items():
                c_spool.add_metric([table, version, s_name], float(s_cnt))
        else:
            c_spool.add_metric(
                [table, version, "ENGINE_FAULT"], m.get("aegis_rows_spooled_total", 0.0)
            )
        yield c_spool

        # 5. aegis_batches_refused_total{error} (counter)
        c_refused = CounterMetricFamily(
            "aegis_batches_refused_total",
            "Total number of batches refused to the caller",
            labels=["table", "policy_version", "error"],
        )
        refused_errors = getattr(self.gate, "_batches_refused_by_error", {})
        if refused_errors:
            for err_name, err_cnt in refused_errors.items():
                c_refused.add_metric([table, version, err_name], float(err_cnt))
        else:
            c_refused.add_metric(
                [table, version, "none"], m.get("aegis_batches_refused_total", 0.0)
            )
        yield c_refused

        # 6. aegis_batch_evaluation_seconds (histogram)
        h_eval = HistogramMetricFamily(
            "aegis_batch_evaluation_seconds",
            "Histogram of per-batch evaluation duration in seconds",
            labels=["table", "policy_version"],
        )
        buckets: list[tuple[str, float]] = []
        for b in HISTOGRAM_BUCKETS:
            key = f'aegis_batch_evaluation_seconds_bucket{{le="{b}"}}'
            buckets.append((str(b), m.get(key, 0.0)))
        inf_key = 'aegis_batch_evaluation_seconds_bucket{le="+Inf"}'
        buckets.append(("+Inf", m.get(inf_key, m.get("aegis_batch_evaluation_seconds_count", 0.0))))
        h_sum = m.get("aegis_batch_evaluation_seconds_sum", 0.0)
        h_eval.add_metric(base_labels, buckets, sum_value=h_sum)
        yield h_eval

        # 7. aegis_trie_classes (gauge)
        g_classes = GaugeMetricFamily(
            "aegis_trie_classes",
            "Total distinct equivalence classes in Stage 2 trie",
            labels=["table", "policy_version"],
        )
        g_classes.add_metric(base_labels, m.get("aegis_trie_classes", 0.0))
        yield g_classes

        # 8. aegis_trie_memory_bytes (gauge)
        g_mem = GaugeMetricFamily(
            "aegis_trie_memory_bytes",
            "Memory consumed by Stage 2 trie structure in bytes",
            labels=["table", "policy_version"],
        )
        g_mem.add_metric(base_labels, m.get("aegis_trie_memory_bytes", 0.0))
        yield g_mem

        # 9. aegis_trie_watermark_lag_seconds (gauge)
        g_lag = GaugeMetricFamily(
            "aegis_trie_watermark_lag_seconds",
            "Lag between current wall-clock and trie watermark in seconds",
            labels=["table", "policy_version"],
        )
        g_lag.add_metric(base_labels, m.get("aegis_trie_watermark_lag_seconds", 0.0))
        yield g_lag

        # 10. aegis_snapshot_age_seconds (gauge)
        g_snap = GaugeMetricFamily(
            "aegis_snapshot_age_seconds",
            "Elapsed seconds since the most recent snapshot persistence",
            labels=["table", "policy_version"],
        )
        g_snap.add_metric(base_labels, m.get("aegis_snapshot_age_seconds", 0.0))
        yield g_snap

        # 11. aegis_spool_batches (gauge)
        g_spool_b = GaugeMetricFamily(
            "aegis_spool_batches",
            "Count of emergency spool batch files currently on disk",
            labels=["table", "policy_version"],
        )
        g_spool_b.add_metric(base_labels, m.get("aegis_spool_batches", 0.0))
        yield g_spool_b

        # 12. aegis_quarantine_open_rows (gauge)
        g_q_open = GaugeMetricFamily(
            "aegis_quarantine_open_rows",
            "Total number of unreleased rows currently in quarantine",
            labels=["table", "policy_version"],
        )
        g_q_open.add_metric(base_labels, m.get("aegis_quarantine_open_rows", 0.0))
        yield g_q_open

        # 12b. aegis_quarantine_oldest_age_seconds & aegis_policy_epoch (gauges)
        g_q_age = GaugeMetricFamily(
            "aegis_quarantine_oldest_age_seconds",
            "Age in seconds of the oldest currently quarantined record",
            labels=["table", "policy_version"],
        )
        g_q_age.add_metric(base_labels, m.get("aegis_quarantine_oldest_age_seconds", 0.0))
        yield g_q_age

        g_epoch = GaugeMetricFamily(
            "aegis_policy_epoch",
            "Active policy epoch counter for the protected table",
            labels=["table", "policy_version"],
        )
        g_epoch.add_metric(base_labels, m.get("aegis_policy_epoch", 1.0))
        yield g_epoch

        # 13. aegis_reconciler_released_total (counter)
        c_rel = CounterMetricFamily(
            "aegis_reconciler_released_total",
            "Total quarantined rows released by reconciler into storage",
            labels=["table", "policy_version"],
        )
        c_rel.add_metric(base_labels, m.get("aegis_reconciler_released_total", 0.0))
        yield c_rel

        # 14. aegis_stage1_knockout_ratio{clique} (gauge)
        g_ko = GaugeMetricFamily(
            "aegis_stage1_knockout_ratio",
            "Knockout ratio of Stage 1 per clique",
            labels=["table", "policy_version", "clique"],
        )
        cliques = self.gate.policy.raw.get("stage1", {}).get("cliques", [])
        if cliques:
            for idx in range(len(cliques)):
                ratio = m.get(f"aegis_stage1_knockout_ratio_clique_{idx}", 0.0)
                g_ko.add_metric([table, version, str(idx)], ratio)
        else:
            g_ko.add_metric([table, version, "0"], 0.0)
        yield g_ko

        # 15. aegis_degraded_mode (gauge)
        g_deg = GaugeMetricFamily(
            "aegis_degraded_mode",
            "1 if the gate is currently operating in degraded mode, 0 otherwise",
            labels=["table", "policy_version"],
        )
        g_deg.add_metric(base_labels, m.get("aegis_degraded_mode", 0.0))
        yield g_deg

        # 16. aegis_cross_check_failures_total (counter)
        c_cc = CounterMetricFamily(
            "aegis_cross_check_failures_total",
            "Total consistency cross-check failures detected",
            labels=["table", "policy_version"],
        )
        c_cc.add_metric(base_labels, m.get("aegis_cross_check_failures_total", 0.0))
        yield c_cc

        # 17. aegis_erosion_events_total (counter) (AEG-DEL-003)
        c_ero = CounterMetricFamily(
            "aegis_erosion_events_total",
            "Total erosion events where class size dropped below k",
            labels=["table", "policy_version"],
        )
        c_ero.add_metric(base_labels, m.get("aegis_erosion_events_total", 0.0))
        yield c_ero

        # 18. aegis_foreign_writes_detected_total (counter) (AEG-ENF-003)
        c_fw = CounterMetricFamily(
            "aegis_foreign_writes_detected_total",
            "Total storage commits detected without Aegis metadata",
            labels=["table", "policy_version"],
        )
        c_fw.add_metric(base_labels, m.get("aegis_foreign_writes_detected_total", 0.0))
        yield c_fw


def register_collector(
    gate: AegisGate, registry: Optional[CollectorRegistry] = None
) -> AegisMetricsCollector:
    """Register custom Aegis metrics collector with a Prometheus CollectorRegistry."""
    target_registry = registry or REGISTRY
    collector = AegisMetricsCollector(gate)
    target_registry.register(collector)
    return collector


def unregister_collector(
    collector: AegisMetricsCollector, registry: Optional[CollectorRegistry] = None
) -> None:
    """Unregister Aegis metrics collector from the Prometheus CollectorRegistry."""
    target_registry = registry or REGISTRY
    try:
        target_registry.unregister(collector)
    except KeyError:
        pass

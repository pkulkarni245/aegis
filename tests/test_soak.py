"""Soak test integration per AEG-SOAK-001.

Validates stability under continuous admissions, crash-restart recovery cycles,
storage adapter fault injection, and memory RSS bounds.
"""

from __future__ import annotations

from pathlib import Path

from benchmarks.soak_test import run_soak_test


def test_soak_stability_and_memory_rss(tmp_path: Path) -> None:
    """AEG-SOAK-001: Run soak test cycle and verify memory RSS growth <= 5%."""
    state_dir = tmp_path / "soak_state"
    report = run_soak_test(
        state_dir=state_dir,
        iterations=50,
        warmup_iterations=10,
        batch_size=20,
        restart_every=15,
        inject_fault_every=10,
    )

    assert report["status"] == "success"
    assert report["iterations"] == 50
    assert report["total_admissions"] == 1000
    assert report["restarts_count"] >= 3
    assert report["faults_injected"] >= 4
    assert report["passed"] is True
    assert report["rss_growth_pct"] <= 5.0

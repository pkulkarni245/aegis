"""Test that example scripts run cleanly in CI (Task T25)."""

from __future__ import annotations

from examples.duckdb_streaming_gate import run_streaming_example


def test_duckdb_streaming_gate_example() -> None:
    """Verify that examples/duckdb_streaming_gate.py runs without errors."""
    exit_code = run_streaming_example()
    assert exit_code == 0

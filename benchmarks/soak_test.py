"""Aegis Long-Running Soak and Stability Test Runner (AEG-SOAK-001).

Validates continuous admission stability, crash/recovery cycles, adapter fault
injection, and memory RSS bounds (growth <= 5.0% post-warmup).
"""

from __future__ import annotations

import argparse
import gc
import json
import logging
import os
import resource
import time
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pyarrow as pa
from aegis.adapters.memory import MemoryAdapter
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy

logger = logging.getLogger("aegis.soak")


def get_current_rss_kb() -> int:
    """Return process RSS in KiB from /proc/self/status or resource.getrusage."""
    if os.path.exists("/proc/self/status"):
        try:
            with open("/proc/self/status", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        parts = line.split()
                        return int(parts[1])
        except Exception:
            pass
    # Fallback to getrusage (in Linux ru_maxrss is KiB)
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def _make_soak_policy(table_name: str = "soak_patients", k: int = 5) -> Policy:
    data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": table_name, "adapter": "memory"},
        "enforcement": {
            "approved_by": "sec_officer",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Production event stream validation",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string", "normalize": {"zero_pad": 5}},
        ],
        "anchors": ["age", "zip"],
        "identifiers": [],
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "retention_days": 30,
            "namespace": "soak_quarantine",
        },
    }
    return Policy.load(data)


def run_soak_test(
    state_dir: Path,
    *,
    iterations: int = 100,
    warmup_iterations: int = 20,
    batch_size: int = 50,
    restart_every: int = 25,
    inject_fault_every: int = 15,
) -> dict[str, Any]:
    """Execute continuous admissions, restarts, fault injections, and verify memory RSS growth."""
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    policy = _make_soak_policy()
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
    adapter = MemoryAdapter(schema=schema)

    audit_key = b"\x01" * 32
    spool_key = b"\x02" * 32

    def create_gate() -> AegisGate:
        g = AegisGate(
            policy=policy,
            adapter=adapter,
            state_dir=state_dir,
            audit_key=audit_key,
            spool_key=spool_key,
        )
        g.open()
        return g

    gate = create_gate()
    total_admissions = 0
    restarts_count = 0
    faults_injected = 0
    post_warmup_rss_kb = 0
    orig_commit = adapter.commit

    start_time = time.monotonic()

    try:
        for i in range(iterations):
            # Warmup RSS measurement
            if i == warmup_iterations:
                gc.collect()
                post_warmup_rss_kb = get_current_rss_kb()

            # Simulated process restart / snapshot reload
            if i > 0 and restart_every > 0 and i % restart_every == 0:
                assert gate._snapshotter is not None
                gate._snapshotter.write_snapshot_now()
                gate.close()
                gate = create_gate()
                restarts_count += 1

            # Intermittent adapter fault injection
            if i > 0 and inject_fault_every > 0 and i % inject_fault_every == 0:
                faults_injected += 1
                setattr(
                    adapter,
                    "commit",
                    MagicMock(side_effect=IOError("Transient storage error")),
                )
                try:
                    faulty_rows = [
                        {"age": 30 + (i % 5), "zip": "94107", "id": f"fault_{i}_{j}"}
                        for j in range(batch_size)
                    ]
                    b_fault = pa.RecordBatch.from_pylist(faulty_rows, schema=schema)
                    res = gate.admit(b_fault, f"batch_fault_{i}")
                    assert res.verdict == BatchVerdict.SPOOLED
                finally:
                    setattr(adapter, "commit", orig_commit)

            # Standard batch admission
            rows = [
                {"age": 20 + ((i + j) % 10), "zip": f"{94100 + (j % 5)}", "id": f"row_{i}_{j}"}
                for j in range(batch_size)
            ]
            batch = pa.RecordBatch.from_pylist(rows, schema=schema)
            gate.admit(batch, f"batch_{i}")
            total_admissions += batch_size

        gc.collect()
        final_rss_kb = get_current_rss_kb()
        if post_warmup_rss_kb == 0:
            post_warmup_rss_kb = final_rss_kb

        rss_growth_pct = ((final_rss_kb - post_warmup_rss_kb) / max(1, post_warmup_rss_kb)) * 100.0
        passed = rss_growth_pct <= 5.0

        elapsed = time.monotonic() - start_time

        return {
            "status": "success",
            "passed": passed,
            "iterations": iterations,
            "total_admissions": total_admissions,
            "restarts_count": restarts_count,
            "faults_injected": faults_injected,
            "post_warmup_rss_kb": post_warmup_rss_kb,
            "final_rss_kb": final_rss_kb,
            "rss_growth_pct": round(rss_growth_pct, 2),
            "elapsed_seconds": round(elapsed, 2),
        }
    finally:
        gate.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Aegis Soak and Stability Test Runner")
    parser.add_argument("--iterations", type=int, default=100, help="Total admission iterations")
    parser.add_argument("--warmup", type=int, default=20, help="Warmup iterations")
    parser.add_argument("--batch-size", type=int, default=100, help="Rows per batch")
    parser.add_argument("--state-dir", type=str, default="./soak_state", help="State directory")
    args = parser.parse_args()

    report = run_soak_test(
        Path(args.state_dir),
        iterations=args.iterations,
        warmup_iterations=args.warmup,
        batch_size=args.batch_size,
    )
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()

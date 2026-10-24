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
from aegis.adapters.base import StorageAdapter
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


def _make_soak_policy(
    table_name: str = "soak_patients",
    adapter_name: str = "memory",
    db_path: str = "soak.duckdb",
    k: int = 5,
) -> Policy:
    table_cfg: dict[str, Any] = {"name": table_name, "adapter": adapter_name}
    if adapter_name == "duckdb":
        table_cfg["database"] = db_path

    data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": table_cfg,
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
    duration_seconds: float | None = None,
    log_every: int = 1000,
    adapter_type: str = "memory",
) -> dict[str, Any]:
    """Execute continuous admissions, restarts, fault injections, and verify memory RSS growth."""
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    schema = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])

    adapter: StorageAdapter
    if adapter_type == "duckdb":
        from aegis.adapters.duckdb import DuckDBAdapter

        db_path = str(state_dir / "soak.duckdb")
        policy = _make_soak_policy(adapter_name="duckdb", db_path=db_path)
        adapter = DuckDBAdapter(
            database=db_path,
            table="soak_patients",
            initial_schema=schema,
        )
        adapter.connect()
        adapter.prepare()
    else:
        policy = _make_soak_policy(adapter_name="memory")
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
    last_log_time = start_time

    try:
        i = 0
        while True:
            now = time.monotonic()
            if duration_seconds is not None:
                if now - start_time >= duration_seconds:
                    break
            elif i >= iterations:
                break

            # Warmup RSS measurement
            if i == warmup_iterations:
                gc.collect()
                post_warmup_rss_kb = get_current_rss_kb()
                logger.info(
                    "warmup_complete iterations=%d post_warmup_rss_kb=%d",
                    i,
                    post_warmup_rss_kb,
                )

            # Simulated process restart / snapshot reload
            if i > 0 and restart_every > 0 and i % restart_every == 0:
                assert gate._snapshotter is not None
                # Alternate between clean snapshots and sudden crash recovery (replaying from storage watermark)
                if restarts_count % 2 == 0:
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

            if log_every > 0 and (i % log_every == 0 or now - last_log_time >= 30.0):
                current_rss = get_current_rss_kb()
                growth = (
                    ((current_rss - post_warmup_rss_kb) / max(1, post_warmup_rss_kb) * 100.0)
                    if post_warmup_rss_kb > 0
                    else 0.0
                )
                rate = total_admissions / max(0.001, now - start_time)
                print(
                    f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] iter={i} "
                    f"admitted={total_admissions} restarts={restarts_count} "
                    f"faults={faults_injected} rss_kb={current_rss} "
                    f"growth={growth:.2f}% rate={rate:.0f} rows/s",
                    flush=True,
                )
                last_log_time = now

            i += 1

        gc.collect()
        final_rss_kb = get_current_rss_kb()
        if post_warmup_rss_kb == 0:
            post_warmup_rss_kb = final_rss_kb

        rss_growth_pct = ((final_rss_kb - post_warmup_rss_kb) / max(1, post_warmup_rss_kb)) * 100.0
        passed = rss_growth_pct <= 5.0

        elapsed = time.monotonic() - start_time

        from aegis.verifier import verify_index
        verification = verify_index(gate)
        verification_dict = verification.to_dict()

        return {
            "status": "success",
            "passed": passed and verification.valid,
            "iterations": iterations,
            "total_admissions": total_admissions,
            "restarts_count": restarts_count,
            "faults_injected": faults_injected,
            "post_warmup_rss_kb": post_warmup_rss_kb,
            "final_rss_kb": final_rss_kb,
            "rss_growth_pct": round(rss_growth_pct, 2),
            "elapsed_seconds": round(elapsed, 2),
            "verify_index": verification_dict,
        }
    finally:
        gate.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Aegis Soak and Stability Test Runner")
    parser.add_argument("--iterations", type=int, default=100, help="Total admission iterations")
    parser.add_argument("--warmup", type=int, default=20, help="Warmup iterations")
    parser.add_argument("--batch-size", type=int, default=100, help="Rows per batch")
    parser.add_argument(
        "--restart-every", type=int, default=100, help="Restart gate every N iterations"
    )
    parser.add_argument(
        "--inject-fault-every", type=int, default=50, help="Inject fault every N iterations"
    )
    parser.add_argument(
        "--duration-seconds", type=float, default=None, help="Duration to run in seconds"
    )
    parser.add_argument(
        "--duration-hours", type=float, default=None, help="Duration to run in hours"
    )
    parser.add_argument(
        "--adapter",
        type=str,
        default="duckdb",
        choices=["memory", "duckdb"],
        help="Storage adapter to use (default: duckdb)",
    )
    parser.add_argument(
        "--log-every", type=int, default=1000, help="Log progress every N iterations"
    )
    parser.add_argument("--state-dir", type=str, default="./soak_state", help="State directory")
    args = parser.parse_args()

    duration = args.duration_seconds
    if args.duration_hours is not None:
        duration = args.duration_hours * 3600.0

    report = run_soak_test(
        Path(args.state_dir),
        iterations=args.iterations,
        warmup_iterations=args.warmup,
        batch_size=args.batch_size,
        restart_every=args.restart_every,
        inject_fault_every=args.inject_fault_every,
        duration_seconds=duration,
        log_every=args.log_every,
        adapter_type=args.adapter,
    )
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()

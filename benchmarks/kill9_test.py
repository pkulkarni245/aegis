#!/usr/bin/env python3
"""Real SIGKILL crash test for the Aegis gate on a persistent DuckDB table.

Each round starts a fresh worker *process* that opens the gate and ingests
random micro-batches (a mix of common and rare classes, so both admission and
quarantine/release paths run). After a random delay the parent sends SIGKILL
(no shutdown hooks, no snapshot flush). The parent then reopens the gate and
checks:

  1. No class in the published table has fewer than k rows (admission safety).
  2. `verify_index` finds no over-counted classes (the in-memory index never
     believes in rows that are not in storage).

Usage:
    python benchmarks/kill9_test.py --rounds 200 --workdir /path/to/dir
"""

from __future__ import annotations

import argparse
import json
import os
import random
import signal
import subprocess
import sys
import time
import uuid
import warnings
from pathlib import Path
from typing import Any

import pyarrow as pa

K = 5
TABLE = "patients"
SCHEMA = pa.schema([("age", pa.int64()), ("zip", pa.string()), ("id", pa.string())])
AUDIT_KEY = b"\x01" * 32
SPOOL_KEY = b"\x02" * 32


def make_policy(db_path: str, reconciler: bool = True) -> Any:
    from aegis.policy import Policy

    data: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "integration_mode": "SDK",
        "table": {"name": TABLE, "adapter": "duckdb", "database": db_path},
        "enforcement": {
            "approved_by": "kill9",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": K,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "kill9",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "SIGKILL crash test",
        },
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
        ],
        "identifiers": [],
        "operational_columns": ["id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
    }
    if reconciler:
        data["reconciler"] = {"period_seconds": 0.2}  # release path runs during kills
    return Policy.load(data)


def open_gate(workdir: Path, reconciler: bool = True) -> Any:
    from aegis.adapters.duckdb import DuckDBAdapter
    from aegis.gate import AegisGate

    db_path = str(workdir / "lake.duckdb")
    adapter = DuckDBAdapter(database=db_path, table=TABLE, initial_schema=SCHEMA)
    adapter.connect()
    adapter.prepare()
    gate = AegisGate(
        policy=make_policy(db_path, reconciler),
        adapter=adapter,
        state_dir=workdir / "state",
        spool_dir=workdir / "spool",
        audit_key=AUDIT_KEY,
        spool_key=SPOOL_KEY,
    )
    gate.open()
    return gate, adapter


def worker(workdir: Path) -> None:
    warnings.simplefilter("ignore")
    rng = random.Random(os.getpid())
    gate, _ = open_gate(workdir)
    zips = [f"021{i:02d}" for i in range(30)]
    while True:
        rows = []
        for _ in range(50):
            if rng.random() < 0.7:  # common classes
                age, z = rng.randint(30, 34), rng.choice(zips[:3])
            else:  # long tail, mostly sub-k at first
                age, z = rng.randint(18, 95), rng.choice(zips)
            rows.append({"age": age, "zip": z, "id": uuid.uuid4().hex})
        gate.admit(pa.RecordBatch.from_pylist(rows, schema=SCHEMA), uuid.uuid4().hex)


def check(workdir: Path) -> dict[str, Any]:
    from aegis.verifier import verify_index

    # No background reconciler in the checker, so verification sees a quiescent table
    gate, adapter = open_gate(workdir, reconciler=False)
    try:
        con = adapter._get_con()
        published = con.execute(
            f"SELECT count(*) FROM {adapter.schema}.{adapter.table}"
        ).fetchone()[0]
        below_k = con.execute(
            f"SELECT count(*) FROM (SELECT age, zip, count(*) c "
            f"FROM {adapter.schema}.{adapter.table} GROUP BY ALL) WHERE c < {K}"
        ).fetchone()[0]
        quarantined = con.execute(
            f"SELECT count(*) FROM {adapter.quarantine_schema}.{adapter.table}_quarantine"
        ).fetchone()[0]
        rep = verify_index(gate).to_dict()
        return {
            "published_rows": int(published),
            "quarantine_rows": int(quarantined),
            "classes_below_k": int(below_k),
            "overcounted": len(rep.get("overcounted", [])),
            "undercounted": len(rep.get("undercounted", [])),
            "phantom": int(rep.get("phantom_trie_classes", 0) or 0)
            if not isinstance(rep.get("phantom_trie_classes"), list)
            else len(rep["phantom_trie_classes"]),
            "classes_checked": int(rep.get("classes_checked", 0)),
            "valid": bool(rep.get("valid")),
        }
    finally:
        gate.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rounds", type=int, default=200)
    ap.add_argument("--workdir", required=True)
    ap.add_argument("--min-delay", type=float, default=1.0)
    ap.add_argument("--max-delay", type=float, default=4.0)
    ap.add_argument("--out", default="artifacts/kill9_test.json")
    ap.add_argument("--worker", action="store_true")
    args = ap.parse_args()
    workdir = Path(args.workdir)

    if args.worker:
        worker(workdir)
        return 0

    workdir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)
    failures = []
    last: dict[str, Any] = {}
    t_start = time.monotonic()
    for r in range(1, args.rounds + 1):
        p = subprocess.Popen(
            [sys.executable, __file__, "--worker", "--workdir", str(workdir)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(rng.uniform(args.min_delay, args.max_delay))
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        last = check(workdir)
        ok = last["classes_below_k"] == 0 and last["overcounted"] == 0 and last["phantom"] == 0
        if not ok:
            failures.append({"round": r, **last})
        print(f"round {r}: {'ok' if ok else 'FAIL'} {last}", flush=True)

    out = {
        "sigkills": args.rounds,
        "k": K,
        "failures": failures,
        "final_state": last,
        "elapsed_seconds": round(time.monotonic() - t_start, 1),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

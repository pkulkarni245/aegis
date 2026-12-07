#!/usr/bin/env python3
"""Same-table, same-machine comparison of commit-time k-anonymity checks.

All four approaches answer the same question for the same 1,000-row
micro-batches against the same historical table (real NYC TLC data):

    "For every class in this batch, is c_hist + c_batch >= k?"

1. Full scan per commit   - DuckDB GROUP BY over the historical Parquet files
2. Maintained count table - DuckDB in-memory aggregate table joined with the batch
3. Python dict counts     - precomputed dict lookup (what most people would write first)
4. Aegis engine           - Stage 1 + Stage 2 (Rust), evaluation only

Aegis decisions are additionally checked row-by-row against exact ground truth
for every candidate batch.

Usage:
    python benchmarks/fair_baselines.py --data /path/to/yellow_tripdata_2024-01.parquet
Data: https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2024-01.parquet
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from aegis._core import Engine
from aegis.policy import Policy

QI = [
    "PULocationID",
    "DOLocationID",
    "RatecodeID",
    "passenger_count",
    "payment_type",
    "hour_of_day",
    "distance_tier",
]
K = 5


def load_table(path: str) -> pa.Table:
    tab = pq.read_table(
        path,
        columns=[
            "PULocationID",
            "DOLocationID",
            "RatecodeID",
            "passenger_count",
            "payment_type",
            "trip_distance",
            "tpep_pickup_datetime",
        ],
    )
    dist = tab["trip_distance"]
    tier = pc.case_when(
        pc.make_struct(
            pc.less(dist, 1.0),
            pc.less(dist, 2.0),
            pc.less(dist, 3.0),
            pc.less(dist, 5.0),
            pc.less(dist, 10.0),
        ),
        0,
        1,
        2,
        3,
        4,
        5,
    )
    n = tab.num_rows
    cols = {
        "subject_token": pa.array([f"t{i}" for i in range(n)]),
        "PULocationID": pc.cast(tab["PULocationID"], pa.int64()),
        "DOLocationID": pc.cast(tab["DOLocationID"], pa.int64()),
        "RatecodeID": pc.cast(pc.fill_null(tab["RatecodeID"], 1), pa.int64()),
        "passenger_count": pc.cast(pc.fill_null(tab["passenger_count"], 1), pa.int64()),
        "payment_type": pc.cast(pc.fill_null(tab["payment_type"], 1), pa.int64()),
        "hour_of_day": pc.cast(pc.hour(tab["tpep_pickup_datetime"]), pa.int64()),
        "distance_tier": pc.cast(tier, pa.int64()),
        "diagnosis": pa.array(["x"] * n),
    }
    return pa.table(cols)


def make_policy() -> Policy:
    return Policy.load(
        {
            "policy_version": "1.0.0",
            "status": "approved",
            "mode": "ENFORCE",
            "enforcement": {
                "approved_by": "bench@aegis",
                "approved_at": "2026-10-16T00:00:00Z",
                "strict_enforcement": True,
            },
            "k": K,
            "subject_model": "EVENT",
            "integration_mode": "SDK",
            "table": {"adapter": "memory", "name": "nyc"},
            "identifiers": [{"column": "subject_token", "form": "KEYED_TOKEN"}],
            "operational_columns": [],
            "sensitive_columns": ["diagnosis"],
            "quasi_identifiers": [{"column": c, "type": "integer"} for c in QI],
            "stage1": {
                "enabled": True,
                "cliques": [
                    ["PULocationID", "DOLocationID"],
                    ["hour_of_day", "distance_tier"],
                    ["passenger_count", "RatecodeID", "payment_type"],
                ],
            },
            "event_attestation": {
                "attested_by": "bench",
                "attested_at": "2026-10-16T00:00:00Z",
                "reason": "fair baseline benchmark",
            },
        }
    )


def pct(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * q))]


def summarize(values: list[float]) -> dict[str, float]:
    return {
        "p50_ms": round(statistics.median(values), 3),
        "p99_ms": round(pct(values, 0.99), 3),
        "n": len(values),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--batch-size", type=int, default=1_000)
    ap.add_argument("--scan-batches", type=int, default=20)
    ap.add_argument("--latency-batches", type=int, default=200)
    ap.add_argument("--out", default="artifacts/fair_baselines.json")
    args = ap.parse_args()

    table = load_table(args.data)
    n_hist = int(table.num_rows * 0.80)
    hist = table.slice(0, n_hist)
    stream = table.slice(n_hist)
    bs = args.batch_size
    batches = [
        stream.slice(o, bs).combine_chunks().to_batches()[0]
        for o in range(0, stream.num_rows - bs + 1, bs)
    ]
    print(f"history={hist.num_rows:,} rows  candidate batches={len(batches)} x {bs}")

    # Historical table as 20 Parquet files (lakehouse layout)
    tmp = Path(tempfile.mkdtemp(prefix="aegis_fair_"))
    files = []
    step = hist.num_rows // 20
    for i in range(20):
        part = hist.slice(i * step, step if i < 19 else hist.num_rows - i * step)
        f = tmp / f"part_{i:02d}.parquet"
        pq.write_table(part.select(QI), f, compression="snappy")
        files.append(str(f))
    parquet_mb = sum(os.path.getsize(f) for f in files) / 1e6

    keycols = ", ".join(QI)
    results: dict[str, object] = {}

    # Ground truth (also the "Python dict count table" baseline); measure its memory
    import gc
    import tracemalloc

    cols_py = [hist[c].to_pylist() for c in QI]
    gc.collect()
    tracemalloc.start()
    hist_counts = Counter(zip(*cols_py))
    dict_bytes, _ = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    del cols_py

    def truth(batch: pa.RecordBatch) -> list[bool]:
        keys = list(zip(*[batch.column(c).to_pylist() for c in QI]))
        bc = Counter(keys)
        return [hist_counts.get(t, 0) + bc[t] >= K for t in keys]

    # 1. Full scan per commit (DuckDB over Parquet files)
    con = duckdb.connect()
    file_list = "[" + ", ".join(f"'{f}'" for f in files) + "]"
    scan_lat = []
    for i, b in enumerate(batches[: args.scan_batches]):
        con.register("batch", pa.Table.from_batches([b]))
        t0 = time.perf_counter()
        con.execute(
            f"""
            WITH bc AS (SELECT {keycols}, count(*) AS c FROM batch GROUP BY ALL),
                 h  AS (SELECT {keycols}, count(*) AS c FROM read_parquet({file_list})
                        GROUP BY ALL)
            SELECT bc.*, coalesce(h.c, 0) FROM bc LEFT JOIN h USING ({keycols})
            """
        ).fetchall()
        scan_lat.append((time.perf_counter() - t0) * 1000)
        con.unregister("batch")
    results["full_scan_per_commit"] = summarize(scan_lat)

    # 2. Maintained count table (DuckDB, in memory)
    con.execute(
        f"CREATE TABLE counts AS SELECT {keycols}, count(*) AS c "
        f"FROM read_parquet({file_list}) GROUP BY ALL"
    )
    mat_lat = []
    for b in batches[: args.latency_batches]:
        con.register("batch", pa.Table.from_batches([b]))
        t0 = time.perf_counter()
        con.execute(
            f"""
            WITH bc AS (SELECT {keycols}, count(*) AS c FROM batch GROUP BY ALL)
            SELECT bc.*, coalesce(counts.c, 0) FROM bc LEFT JOIN counts USING ({keycols})
            """
        ).fetchall()
        mat_lat.append((time.perf_counter() - t0) * 1000)
        con.unregister("batch")
    results["duckdb_count_table"] = summarize(mat_lat)

    # 3. Python dict count table
    dict_lat = []
    for b in batches[: args.latency_batches]:
        t0 = time.perf_counter()
        truth(b)
        dict_lat.append((time.perf_counter() - t0) * 1000)
    results["python_dict_count_table"] = summarize(dict_lat)

    # 4. Aegis engine (Stage 1 + Stage 2)
    policy = make_policy()
    engine = Engine(policy.json_str, audit_key=None, spool_key=None, spool_key_id=None)
    t0 = time.perf_counter()
    engine.build_begin("wm-0")
    bounds = []
    for i, f in enumerate(files):
        part = hist.slice(i * step, step if i < 19 else hist.num_rows - i * step)
        for rb in part.to_batches():
            engine.build_feed(rb)
        row = {"unit_id": f"part_{i:02d}", "row_count": part.num_rows}
        for c in QI:
            mm = pc.min_max(part[c]).as_py()
            row[f"{c}__min"], row[f"{c}__max"] = mm["min"], mm["max"]
        bounds.append(row)
    engine.build_finish()
    engine.set_stage1_bounds("wm-0", pa.Table.from_pylist(bounds).to_batches()[0], True)
    build_s = time.perf_counter() - t0
    metrics = engine.metrics()

    engine.evaluate(batches[0], "warmup", batch_id_column=False)
    aegis_lat = []
    for i, b in enumerate(batches[: args.latency_batches]):
        t0 = time.perf_counter()
        engine.evaluate(b, f"b{i}", batch_id_column=False)
        aegis_lat.append((time.perf_counter() - t0) * 1000)
    results["aegis_engine"] = summarize(aegis_lat)

    # Exactness: every candidate batch, row by row
    mismatches = 0
    rows_checked = 0
    for i, b in enumerate(batches):
        plan = engine.evaluate(b, f"p{i}", batch_id_column=False)
        got = [v == "ADMITTED" for v in plan.row_verdicts.to_pylist()]
        exp = truth(b)
        mismatches += sum(1 for g, e in zip(got, exp) if g != e)
        rows_checked += len(exp)

    out = {
        "machine": {
            "cpu": platform.processor() or platform.machine(),
            "cores": os.cpu_count(),
            "python": platform.python_version(),
            "duckdb": duckdb.__version__,
        },
        "history_rows": hist.num_rows,
        "history_parquet_mb": round(parquet_mb, 2),
        "batch_size": bs,
        "k": K,
        "distinct_classes": len(hist_counts),
        "aegis_build_seconds": round(build_s, 3),
        "aegis_trie_memory_bytes": int(metrics.get("aegis_trie_memory_bytes", 0)),
        "python_dict_memory_bytes": int(dict_bytes),
        "latency": results,
        "aegis_exactness": {"rows_checked": rows_checked, "mismatches": mismatches},
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

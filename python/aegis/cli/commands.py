"""CLI subcommand handlers for Aegis."""

from __future__ import annotations

import argparse
import hashlib
import json
import signal
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa

from aegis._core import Engine, check_policy_transition
from aegis.cli.utils import (
    adapter_from_policy,
    is_authorized,
    read_arrow_file,
    write_file_mode_0600,
)
from aegis.exceptions import PolicyValidationError
from aegis.gate import AegisGate
from aegis.keys import load_audit_key, load_spool_key, load_vault_keyring
from aegis.policy import Policy
from aegis.profiler import profile
from aegis.profiler.classify import ColumnClassification, arrow_to_aegis_type
from aegis.profiler.report import compute_coarsening_suggestions, estimate_quarantine_rate


def cmd_init(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Initialize adapter metadata and storage tables (LLR-DDB-002)."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)

    if not args.yes:
        if sys.stdin.isatty():
            prompt = (
                f"Initialize Aegis metadata and tables for '{policy.table_name}' "
                f"using adapter '{policy.adapter_name}'? [y/N]: "
            )
            try:
                resp = input(prompt)
                if resp.strip().lower() not in ("y", "yes"):
                    return 0, {
                        "initialized": False,
                        "table": policy.table_name,
                        "message": "Initialization aborted by user.",
                    }
            except (EOFError, KeyboardInterrupt):
                return 0, {
                    "initialized": False,
                    "table": policy.table_name,
                    "message": "Initialization aborted.",
                }
        else:
            return 0, {
                "initialized": False,
                "table": policy.table_name,
                "message": "Non-interactive terminal without --yes flag.",
            }

    adapter.prepare()
    return 0, {
        "initialized": True,
        "table": policy.table_name,
        "adapter": policy.adapter_name,
    }


def cmd_profile(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Run profiler on storage adapter and emit draft policy and report."""
    from aegis.adapters.duckdb import DuckDBAdapter

    adapter = DuckDBAdapter(database=args.source, table=args.table)
    out_policy_path = Path(args.out or "policy.json")
    out_report_path = Path(args.report_out or "profile-report.json")
    k = args.k if args.k is not None else 5
    sample_size = args.sample_size if args.sample_size is not None else 10_000
    estimate_mode = args.estimate or "full"

    res = profile(
        adapter,
        k=k,
        sample_size=sample_size,
        estimate_mode=estimate_mode,
        policy_path=out_policy_path,
        report_path=out_report_path,
    )

    return 0, {
        "status": "draft",
        "policy_file": str(out_policy_path),
        "report_file": str(out_report_path),
        "columns_classified": len(res.report.classifications),
        "proposed_cliques": len(res.report.cliques),
        "projected_quarantine_rate": res.report.projected_quarantine_rate,
        "coarsening_suggestions_count": len(res.report.coarsening_suggestions),
    }


def cmd_policy_validate(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Validate policy schema and semantics (AEG-POL-001..010)."""
    file_path = Path(args.file)
    if not file_path.exists():
        return 3, {"valid": False, "error": f"Policy file not found: {file_path}"}

    try:
        policy = Policy.load(file_path)
        return 0, {
            "valid": True,
            "policy_version": policy.policy_version,
            "policy_hash": policy.policy_hash,
            "schema_signature": policy.schema_signature,
            "status": policy.status,
            "mode": policy.mode,
        }
    except PolicyValidationError as e:
        return 1, {
            "valid": False,
            "errors": e.errors,
        }


def cmd_policy_check_transition(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Classify policy transition (IDENTICAL | PURE_COARSENING | BOUNDARY_SHIFT)."""
    old_pol = Policy.load(args.old)
    new_pol = Policy.load(args.new)
    report = check_policy_transition(old_pol.json_str, new_pol.json_str)
    return 0, dict(report)


def cmd_policy_migrate(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Execute dual-mode policy migration (coarsening rewrite or epoch cutover)."""
    old_pol = Policy.load(args.from_policy)
    new_pol = Policy.load(args.to_policy)
    adapter = adapter_from_policy(old_pol)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
    keyring = load_vault_keyring()
    gate = AegisGate(policy=old_pol, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        res = gate.migrate_policy(
            new_pol,
            keyring=keyring or None,
            allow_cross_epoch_entity_link=bool(
                getattr(args, "allow_cross_epoch_entity_link", False)
            ),
        )
        return 0, res
    finally:
        gate.close()


def cmd_audit(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Perform offline audit of candidate records against baseline data (Section 15.2)."""
    policy = Policy.load(args.policy)
    baseline_tbl = read_arrow_file(args.baseline)
    candidates_tbl = read_arrow_file(args.candidates)

    audit_key, _ = load_audit_key()
    spool_key, spool_key_id = load_spool_key()
    engine = Engine(
        policy.json_str,
        audit_key=audit_key,
        spool_key=spool_key,
        spool_key_id=spool_key_id,
    )
    engine.build_begin("audit_baseline_watermark")
    for batch in baseline_tbl.to_batches():
        engine.build_feed(batch)
    engine.build_finish()

    cand_batches = candidates_tbl.combine_chunks().to_batches()
    if not cand_batches:
        return 0, {
            "total": 0,
            "admitted": 0,
            "quarantined": 0,
            "violations": False,
            "reasons": {},
        }

    cand_batch = cand_batches[0]
    plan = engine.evaluate(cand_batch, "audit_batch", batch_id_column=False, path="auto")

    quarantined = plan.counts.get("quarantined", 0)
    admitted = plan.counts.get("admitted", 0)
    total = plan.counts.get("total", 0)

    reason_counts: dict[str, int] = {}
    for r in plan.row_reasons.to_pylist():
        if r:
            reason_counts[r] = reason_counts.get(r, 0) + 1

    exit_code = 1 if quarantined > 0 else 0
    return exit_code, {
        "total": total,
        "admitted": admitted,
        "quarantined": quarantined,
        "violations": quarantined > 0,
        "reasons": reason_counts,
    }


def cmd_shadow_report(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Generate shadow-mode report per AEG-MODE-002 and AEG-MODE-003."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    adapter.connect()

    try:
        from aegis.adapters.duckdb import DuckDBAdapter

        if isinstance(adapter, DuckDBAdapter):
            con = adapter._get_con()
            table_name = f"{adapter.schema}.{adapter.table}"
        else:
            con = duckdb.connect(":memory:")
            sample_tbl = adapter.sample(100_000, 42)
            con.register("shadow_tbl", sample_tbl)
            table_name = "shadow_tbl"

        qis = [q["column"] for q in policy.quasi_identifiers]
        k = policy.k
        subject_model = policy.subject_model
        entity_key = policy.entity_key

        schema = adapter.describe_schema()
        qi_classifications: list[ColumnClassification] = []
        for qi_dict in policy.quasi_identifiers:
            col_name = str(qi_dict["column"])
            aegis_type = None
            if schema.get_field_index(col_name) >= 0:
                aegis_type = arrow_to_aegis_type(schema.field(col_name).type)
            qi_classifications.append(
                ColumnClassification(
                    name=col_name,
                    category="QI",
                    reason="Policy Quasi-Identifier",
                    aegis_type=aegis_type,
                )
            )

        overall_rate = estimate_quarantine_rate(
            con,
            table_name,
            qis,
            k=k,
            subject_model=subject_model,
            entity_key=entity_key,
        )

        per_qi: dict[str, float] = {}
        for col in qis:
            per_qi[col] = estimate_quarantine_rate(
                con,
                table_name,
                [col],
                k=k,
                subject_model=subject_model,
                entity_key=entity_key,
            )

        per_reason: dict[str, float] = {"BELOW_K": overall_rate}

        authorized = is_authorized(args)
        cols_sql = ", ".join(f'"{c}"' for c in qis)
        cnt_expr = (
            f'count(DISTINCT "{entity_key}")'
            if subject_model == "ENTITY" and entity_key
            else "count(*)"
        )
        query = (
            f"SELECT {cols_sql}, {cnt_expr} AS c "
            f"FROM {table_name} GROUP BY ALL HAVING {cnt_expr} < {k} "
            f"ORDER BY c DESC LIMIT 10"
        )

        try:
            rows = con.execute(query).fetchall()
        except Exception:
            rows = []

        top_classes: list[dict[str, Any]] = []
        for r in rows:
            cnt = int(r[-1])
            if authorized:
                class_vals = {qis[i]: r[i] for i in range(len(qis))}
                top_classes.append({"class": class_vals, "count": cnt})
            else:
                masked_vals = {qis[i]: "***" for i in range(len(qis))}
                raw_repr = str(tuple(r[:-1]))
                class_hash = hashlib.sha256(raw_repr.encode("utf-8")).hexdigest()[:16]
                top_classes.append(
                    {
                        "class": masked_vals,
                        "class_hash": class_hash,
                        "count": cnt,
                    }
                )

        suggestions = compute_coarsening_suggestions(
            con,
            table_name,
            qi_classifications,
            base_quarantine_rate=overall_rate,
            k=k,
            subject_model=subject_model,
            entity_key=entity_key,
        )

        report = {
            "policy_version": policy.policy_version,
            "mode": policy.mode,
            "k": policy.k,
            "overall_projected_quarantine_rate": overall_rate,
            "quarantine_rate_per_qi": per_qi,
            "quarantine_rate_per_reason": per_reason,
            "top_quarantined_classes": top_classes,
            "authorized_view": authorized,
            "coarsening_suggestions": [asdict(s) for s in suggestions],
        }

        if getattr(args, "out", None):
            write_file_mode_0600(Path(args.out), json.dumps(report, indent=2))

        return 0, report
    finally:
        adapter.close()


def cmd_benchmark(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Run benchmark protocol runner per spec Section 10.4."""
    rows_count = int(getattr(args, "rows", 10_000) or 10_000)
    k_val = int(getattr(args, "k", 5) or 5)
    threads_count = int(getattr(args, "threads", 1) or 1)
    batch_size = int(getattr(args, "batch_size", 1_000) or 1_000)

    # 1. Generate or load synthetic test data
    ages = [20 + (i % 60) for i in range(rows_count)]
    zips = [f"{10000 + (i % 50):05d}" for i in range(rows_count)]
    genders = ["M" if i % 2 == 0 else "F" for i in range(rows_count)]
    icd = [f"A{(i % 20):02d}" for i in range(rows_count)]

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("gender", pa.string()),
            ("icd", pa.string()),
        ]
    )
    tbl = pa.table({"age": ages, "zip": zips, "gender": genders, "icd": icd}, schema=schema)

    policy_dict = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "SHADOW",
        "k": k_val,
        "subject_model": "EVENT",
        "integration_mode": "SDK",
        "table": {"adapter": "memory", "name": "bench_tbl"},
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": [],
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
            {"column": "gender", "type": "string"},
            {"column": "icd", "type": "string"},
        ],
        "event_attestation": {
            "attested_by": "bench",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Synthetic benchmark",
        },
    }
    policy = Policy.load(policy_dict)

    audit_key, _ = load_audit_key()
    spool_key, spool_key_id = load_spool_key()
    engine = Engine(
        policy.json_str,
        audit_key=audit_key,
        spool_key=spool_key,
        spool_key_id=spool_key_id,
    )

    # Split: 50% baseline build, 50% stream evaluate
    half = rows_count // 2
    baseline = tbl.slice(0, half)
    stream = tbl.slice(half, rows_count - half)

    t0 = time.perf_counter()
    engine.build_begin("bench_watermark_0")
    for batch in baseline.to_batches(max_chunksize=batch_size):
        engine.build_feed(batch)
    engine.build_finish()
    build_time_s = time.perf_counter() - t0

    # Stream evaluation
    batches = stream.to_batches(max_chunksize=batch_size)
    eval_t0 = time.perf_counter()
    eval_rows = 0
    latencies: list[float] = []

    for idx, b in enumerate(batches):
        bt0 = time.perf_counter()
        plan = engine.evaluate(b, f"bench_batch_{idx}", batch_id_column=False, path="auto")
        latencies.append(time.perf_counter() - bt0)
        eval_rows += plan.counts.get("total", 0)

    total_eval_time = max(1e-6, time.perf_counter() - eval_t0)
    throughput = eval_rows / total_eval_time

    latencies.sort()
    p50 = latencies[len(latencies) // 2] if latencies else 0.0
    p95 = latencies[int(len(latencies) * 0.95)] if latencies else 0.0
    p99 = latencies[int(len(latencies) * 0.99)] if latencies else 0.0

    return 0, {
        "dataset": getattr(args, "dataset", "synthetic"),
        "total_rows": rows_count,
        "evaluated_rows": eval_rows,
        "threads": threads_count,
        "batch_size": batch_size,
        "build_time_s": build_time_s,
        "eval_time_s": total_eval_time,
        "throughput_rows_per_s": throughput,
        "latency_p50_s": p50,
        "latency_p95_s": p95,
        "latency_p99_s": p99,
        "trie_memory_bytes": engine.memory_bytes(),
    }


def cmd_inspect(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Authorized quarantine store inspection per AEG-ADV-002."""
    if not is_authorized(args):
        return 1, {
            "error": "Authorization required to run aegis inspect (AEG-ADV-002).",
            "authorized": False,
        }

    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)

    if getattr(args, "aggregates", False):
        state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
        gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
        gate.open()
        try:
            agg = gate.inspect_aggregates()
            if getattr(args, "out", None):
                write_file_mode_0600(Path(args.out), json.dumps(agg, indent=2))
            return 0, agg
        finally:
            gate.close()

    adapter.connect()

    try:
        from aegis.adapters.base import QuarantineFilter

        limit = int(args.limit) if getattr(args, "limit", None) is not None else 20
        flt = QuarantineFilter(limit=limit)
        q_tbl = adapter.read_quarantined(flt)
        rows = q_tbl.to_pylist()

        result = {
            "table": policy.table_name,
            "count": len(rows),
            "limit": limit,
            "rows": rows,
        }

        if getattr(args, "out", None):
            write_file_mode_0600(Path(args.out), json.dumps(result, indent=2))

        return 0, result
    finally:
        adapter.close()


def cmd_quarantine_drain(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Reconcile and release ready classes from quarantine (AEG-QUA-006, LLR-REC-001..004)."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")

    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        continuous = getattr(args, "continuous", False)
        interval = float(getattr(args, "interval", 10.0) or 10.0)
        if continuous:
            shutdown = threading.Event()

            def _handle_signal(signum: int, frame: Any) -> None:
                shutdown.set()

            old_sigint = signal.signal(signal.SIGINT, _handle_signal)
            old_sigterm = signal.signal(signal.SIGTERM, _handle_signal)
            total_classes = 0
            total_rows = 0
            try:
                while not shutdown.is_set():
                    results = gate.reconcile()
                    released_rows = sum(r.admitted_count for r in results)
                    total_classes += len(results)
                    total_rows += released_rows
                    shutdown.wait(interval)
            finally:
                signal.signal(signal.SIGINT, old_sigint)
                signal.signal(signal.SIGTERM, old_sigterm)
            return 0, {
                "released_classes": total_classes,
                "released_rows": total_rows,
            }
        else:
            results = gate.reconcile()
            released_rows = sum(r.admitted_count for r in results)
            return 0, {
                "released_classes": len(results),
                "released_rows": released_rows,
            }
    finally:
        gate.close()


def cmd_quarantine_reevaluate(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Reevaluate quarantined records under a newly approved policy (AEG-QUA-007)."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")

    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        results = gate.reevaluate_quarantine(
            filter_policy_hash=getattr(args, "filter_policy_hash", None),
            limit=getattr(args, "limit", None),
        )
        admitted = sum(r.admitted_count for r in results)
        quarantined = sum(r.quarantined_count for r in results)
        return 0, {
            "batches_evaluated": len(results),
            "admitted_rows": admitted,
            "remaining_quarantined_rows": quarantined,
        }
    finally:
        gate.close()


def cmd_quarantine_erase(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Quarantine retention and erasure (AEG-QUA-008)."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        if getattr(args, "purge_retention", False):
            purged = gate.purge_retention()
            return 0, {
                "status": "success",
                "action": "purge_retention",
                "purged_records": purged,
            }
        erased = gate.erase_quarantine(
            entity_token=getattr(args, "entity", None),
            batch_id=getattr(args, "batch_id", None),
        )
        return 0, {
            "status": "success",
            "action": "erase",
            "erased_records": erased,
            "entity": getattr(args, "entity", None),
            "batch_id": getattr(args, "batch_id", None),
        }
    finally:
        gate.close()


def cmd_spool_drain(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Drain emergency spool batches in sequence order (AEG-FLT-004, LLR-SPL-005)."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")

    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        results = gate.drain_spool()
        admitted = sum(r.admitted_count for r in results)
        quarantined = sum(r.quarantined_count for r in results)
        spooled = sum(r.spooled_count for r in results)
        return 0, {
            "drained_batches": len(results),
            "admitted_rows": admitted,
            "quarantined_rows": quarantined,
            "spooled_rows": spooled,
        }
    finally:
        gate.close()


def cmd_snapshot_inspect(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Inspect snapshot header, watermark, and checksum integrity (AEG-PER-001..004)."""
    snap_path = Path(args.file)
    if not snap_path.exists():
        return 3, {"integrity": "ERROR", "error": f"Snapshot file not found: {snap_path}"}

    data = snap_path.read_bytes()
    if len(data) < 14:
        return 1, {"integrity": "CORRUPT", "error": "Snapshot file is too small (< 14 bytes)"}

    if data[:8] != b"AEGISSNP":
        return 1, {"integrity": "CORRUPT", "error": "Snapshot magic mismatch"}

    fmt_ver = int.from_bytes(data[8:10], "little")
    if fmt_ver != 1:
        return 1, {"integrity": "CORRUPT", "error": f"Unsupported format version {fmt_ver}"}

    header_len = int.from_bytes(data[10:14], "little")
    if len(data) < 14 + header_len:
        return 1, {"integrity": "CORRUPT", "error": "Truncated snapshot header"}

    try:
        header = json.loads(data[14 : 14 + header_len].decode("utf-8"))
    except Exception as e:
        return 1, {"integrity": "CORRUPT", "error": f"Invalid header JSON: {e}"}

    body = data[14 + header_len :]
    expected_body_len = header.get("body_len")
    if len(body) != expected_body_len:
        return 1, {
            "integrity": "CORRUPT",
            "error": f"Body length mismatch: expected {expected_body_len}, got {len(body)}",
            "header": header,
        }

    actual_sha = hashlib.sha256(body).hexdigest()
    expected_sha = header.get("body_sha256")
    if actual_sha != expected_sha:
        return 1, {
            "integrity": "CORRUPT",
            "error": f"SHA-256 mismatch: expected {expected_sha}, got {actual_sha}",
            "header": header,
        }

    return 0, {
        "integrity": "OK",
        "policy_hash": header.get("policy_hash"),
        "schema_signature": header.get("schema_signature"),
        "watermark": header.get("watermark"),
        "sequence": header.get("sequence"),
        "created_at": header.get("created_at"),
        "classes": header.get("classes"),
        "subject_model": header.get("subject_model"),
        "header": header,
    }


def cmd_stage1_inspect(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Inspect Stage 1 bounds, coverage status, and cliques (AEG-SPA-001..010, LLR-S1-001)."""
    policy = Policy.load(args.policy)
    stage1_conf = policy.raw.get("stage1", {})
    enabled = stage1_conf.get("enabled", False)
    cliques = stage1_conf.get("cliques", [])

    if not enabled:
        return 0, {
            "enabled": False,
            "reason": "Stage 1 not enabled in policy.",
            "cliques": [],
            "coverage_ok": False,
        }

    adapter = adapter_from_policy(policy)
    adapter.connect()
    try:
        qis = [q["column"] for q in policy.quasi_identifiers]
        caps = adapter.capabilities()
        if caps.stage1_bounds:
            bounds = adapter.stage1_bounds(qis)
            coverage_ok = bounds.coverage_ok
            units_count = bounds.table.num_rows
            reason = None if coverage_ok else "Bounds incomplete or table absent"
        else:
            coverage_ok = False
            units_count = 0
            reason = "Adapter does not support Stage 1 bounds"

        return 0, {
            "enabled": True,
            "coverage_ok": coverage_ok,
            "reason": reason,
            "units_count": units_count,
            "cliques": cliques,
            "clique_count": len(cliques),
            "knockout_statistics": {f"clique_{i}": 0.0 for i in range(len(cliques))},
        }
    finally:
        adapter.close()


def cmd_erosion_list(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """List open erosion events per AEG-DEL-004."""
    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        events = gate.open_erosion_events()
        events_data = [
            {
                "class_id": e.class_id,
                "previous_count": e.previous_count,
                "current_count": e.current_count,
                "watermark": e.watermark,
                "created_at": e.created_at,
            }
            for e in events
        ]
        if not events_data:
            ledger_file = state_dir / "ledger" / f"{policy.table_name}.jsonl"
            if ledger_file.exists():
                with open(ledger_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        try:
                            d = json.loads(line)
                            if d.get("event_type") == "EROSION":
                                det = d.get("details", {})
                                cnt = d.get("counts", {})
                                events_data.append(
                                    {
                                        "class_id": str(det.get("class_id", "unknown")),
                                        "previous_count": int(cnt.get("previous_count", 0)),
                                        "current_count": int(cnt.get("current_count", 0)),
                                        "watermark": str(d.get("watermark_after", "")),
                                        "created_at": str(d.get("timestamp", "")),
                                    }
                                )
                        except Exception:
                            pass

        return 0, {
            "status": "success",
            "open_erosion_count": len(events_data),
            "events": events_data,
        }
    finally:
        gate.close()


def cmd_verify_index(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Recompute class counts from storage and compare with Stage 2 (AEG-ENF-004)."""
    from aegis.verifier import verify_index

    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        report = verify_index(gate)
        code = 0 if report.valid else 1
        return code, report.to_dict()
    finally:
        gate.close()


def cmd_ledger_verify(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Verify cryptographic audit ledger signatures, chain, and anchors (AEG-AUD-005)."""
    from aegis.ledger.verify import verify_ledger

    ledger_path = Path(args.ledger)
    public_key_path = Path(args.public_key)
    anchor_path = Path(args.anchor) if getattr(args, "anchor", None) else None

    report = verify_ledger(ledger_path, public_key_path, anchor_path=anchor_path)
    code = 0 if report.valid else 1
    return code, report.to_dict()


def cmd_proxy_serve(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Run Iceberg REST catalog proxy (AEG-ADP-021)."""
    from aegis.proxy.server import IcebergCatalogProxy

    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()

    proxy = IcebergCatalogProxy(
        gate,
        upstream_url=getattr(args, "upstream", "mock"),
        host=getattr(args, "host", "127.0.0.1"),
        port=int(getattr(args, "port", 8181)),
    )
    proxy.start()
    return 0, {
        "status": "listening",
        "host": proxy.host,
        "port": proxy.port,
        "upstream": proxy.upstream_url,
    }


def cmd_monitor(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    """Run Mode M5 operational monitoring poll (AEG-MODE-005)."""
    from prometheus_client import start_http_server

    from aegis.metrics import register_collector
    from aegis.monitor import OperationalMonitor

    policy = Policy.load(args.policy)
    adapter = adapter_from_policy(policy)
    state_dir = Path(getattr(args, "state_dir", "./state") or "./state")
    gate = AegisGate(policy=policy, adapter=adapter, state_dir=state_dir)
    gate.open()
    try:
        export_port = getattr(args, "export_metrics_port", None)
        if export_port:
            register_collector(gate)
            start_http_server(int(export_port))

        watermark_col = getattr(args, "column", None)
        if not watermark_col:
            watermark_col = policy.raw.get("monitor", {}).get("watermark_column", "id")
        monitor = OperationalMonitor(gate, watermark_column=watermark_col)

        continuous = getattr(args, "continuous", False)
        interval = float(getattr(args, "interval", 10.0) or 10.0)
        if continuous:
            shutdown = threading.Event()

            def _handle_signal(signum: int, frame: Any) -> None:
                shutdown.set()

            old_sigint = signal.signal(signal.SIGINT, _handle_signal)
            old_sigterm = signal.signal(signal.SIGTERM, _handle_signal)
            last_report: dict[str, Any] = {}
            try:
                while not shutdown.is_set():
                    rep = monitor.poll_once()
                    last_report = rep.to_dict()
                    shutdown.wait(interval)
            finally:
                signal.signal(signal.SIGINT, old_sigint)
                signal.signal(signal.SIGTERM, old_sigterm)
            return 0, last_report
        else:
            report = monitor.poll_once()
            return 0, report.to_dict()
    finally:
        gate.close()

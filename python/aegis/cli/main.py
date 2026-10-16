"""Main entry point for Aegis CLI per Section 6.20 and Section 15.2."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Callable

from aegis.cli.commands import (
    cmd_audit,
    cmd_benchmark,
    cmd_init,
    cmd_inspect,
    cmd_policy_validate,
    cmd_profile,
    cmd_quarantine_drain,
    cmd_quarantine_erase,
    cmd_quarantine_reevaluate,
    cmd_shadow_report,
    cmd_snapshot_inspect,
    cmd_spool_drain,
    cmd_stage1_inspect,
)
from aegis.cli.utils import setup_logging
from aegis.exceptions import PolicyValidationError


def build_parser() -> argparse.ArgumentParser:
    """Build root CLI parser with all P0 commands and global flags."""
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--json",
        action="store_true",
        help="Emit output in machine-readable JSON format",
    )
    parent.add_argument(
        "--log-level",
        type=str,
        default=None,
        help="Logging level (DEBUG, INFO, WARN, ERROR, CRITICAL)",
    )

    parser = argparse.ArgumentParser(
        prog="aegis",
        description="Aegis: Real-time k-anonymity gate preventing privacy drift",
        parents=[parent],
    )

    subparsers = parser.add_subparsers(dest="command", help="Available Aegis subcommands")

    # 1. init
    p_init = subparsers.add_parser(
        "init",
        parents=[parent],
        help="Initialize storage schemas, metadata, and quarantine tables",
    )
    p_init.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_init.add_argument(
        "--yes", "-y", action="store_true", help="Skip confirmation prompt and proceed"
    )
    p_init.set_defaults(func=cmd_init)

    # 2. profile
    p_profile = subparsers.add_parser(
        "profile",
        parents=[parent],
        help="Profile storage table and generate draft policy & report",
    )
    p_profile.add_argument("--source", required=True, help="Source database file or connection URI")
    p_profile.add_argument("--table", required=True, help="Target table name to profile")
    p_profile.add_argument("--out", default="policy.json", help="Output draft policy file path")
    p_profile.add_argument(
        "--report-out",
        default="profile-report.json",
        help="Output profile report file path",
    )
    p_profile.add_argument(
        "--k", type=int, default=5, help="Target k-anonymity threshold (default 5)"
    )
    p_profile.add_argument(
        "--sample-size", type=int, default=10_000, help="Sample size for statistics"
    )
    p_profile.add_argument(
        "--estimate",
        choices=["full", "sample"],
        default="full",
        help="Quarantine estimation mode",
    )
    p_profile.set_defaults(func=cmd_profile)

    # 3. policy validate
    p_policy = subparsers.add_parser(
        "policy",
        parents=[parent],
        help="Policy management and validation commands",
    )
    policy_sub = p_policy.add_subparsers(dest="policy_command", help="Policy subcommands")
    p_policy_val = policy_sub.add_parser(
        "validate",
        parents=[parent],
        help="Validate policy schema and semantic constraints",
    )
    p_policy_val.add_argument("file", help="Path to policy file (JSON or YAML)")
    p_policy_val.set_defaults(func=cmd_policy_validate)

    # 4. audit
    p_audit = subparsers.add_parser(
        "audit",
        parents=[parent],
        help="Offline audit of candidate files; exits 1 if any row quarantined",
    )
    p_audit.add_argument("--baseline", required=True, help="Path to baseline data file")
    p_audit.add_argument("--candidates", required=True, help="Path to candidate data file to audit")
    p_audit.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_audit.set_defaults(func=cmd_audit)

    # 5. shadow-report
    p_shadow = subparsers.add_parser(
        "shadow-report",
        parents=[parent],
        help="Generate shadow-mode report with quarantine rates and suggestions",
    )
    p_shadow.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_shadow.add_argument("--since", help="Filter evaluation to batches since timestamp")
    p_shadow.add_argument("--out", help="Write report to output file (mode 0600)")
    p_shadow.add_argument(
        "--authorized",
        action="store_true",
        help="Display unmasked class values for authorized stewards",
    )
    p_shadow.set_defaults(func=cmd_shadow_report)

    # 6. benchmark
    p_bench = subparsers.add_parser(
        "benchmark",
        parents=[parent],
        help="Run benchmark protocol runner measuring throughput and latency",
    )
    p_bench.add_argument(
        "--dataset",
        default="synthetic",
        help="Dataset name or path to dataset file",
    )
    p_bench.add_argument("--rows", type=int, default=10_000, help="Number of rows to benchmark")
    p_bench.add_argument("--threads", type=int, default=1, help="Number of worker threads")
    p_bench.add_argument("--batch-size", type=int, default=1_000, help="Batch evaluation size")
    p_bench.add_argument("--k", type=int, default=5, help="Target k parameter")
    p_bench.set_defaults(func=cmd_benchmark)

    # 7. inspect
    p_inspect = subparsers.add_parser(
        "inspect",
        parents=[parent],
        help="Authorized quarantine inspection (AEG-ADV-002)",
    )
    p_inspect.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_inspect.add_argument("--limit", type=int, default=20, help="Maximum rows to inspect")
    p_inspect.add_argument("--out", help="Output file to save inspected rows (mode 0600)")
    p_inspect.add_argument(
        "--authorized", action="store_true", help="Authorize inspection session"
    )
    p_inspect.add_argument("--auth", help="Authorization token")
    p_inspect.add_argument("--auth-token", help="Authorization token")
    p_inspect.set_defaults(func=cmd_inspect)

    # 8. quarantine (drain | reevaluate | erase)
    p_quarantine = subparsers.add_parser(
        "quarantine",
        parents=[parent],
        help="Quarantine reconciliation and reevaluation commands",
    )
    q_sub = p_quarantine.add_subparsers(dest="quarantine_command", help="Quarantine subcommands")

    p_q_drain = q_sub.add_parser(
        "drain",
        parents=[parent],
        help="Reconcile and release ready classes from quarantine",
    )
    p_q_drain.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_q_drain.add_argument("--state-dir", default="./state", help="Directory for state and indices")
    p_q_drain.set_defaults(func=cmd_quarantine_drain)

    p_q_reeval = q_sub.add_parser(
        "reevaluate",
        parents=[parent],
        help="Reevaluate quarantined records under a new policy",
    )
    p_q_reeval.add_argument("--policy", required=True, help="Path to new policy file")
    p_q_reeval.add_argument(
        "--filter-policy-hash",
        help="Only reevaluate rows quarantined under this specific policy hash",
    )
    p_q_reeval.add_argument("--limit", type=int, help="Maximum quarantined records to evaluate")
    p_q_reeval.add_argument(
        "--state-dir", default="./state", help="Directory for state and indices"
    )
    p_q_reeval.set_defaults(func=cmd_quarantine_reevaluate)

    p_q_erase = q_sub.add_parser(
        "erase",
        parents=[parent],
        help="Quarantine retention and erasure (P1 requirement)",
    )
    p_q_erase.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_q_erase.set_defaults(func=cmd_quarantine_erase)

    # 9. spool drain
    p_spool = subparsers.add_parser(
        "spool",
        parents=[parent],
        help="Emergency spool management commands",
    )
    spool_sub = p_spool.add_subparsers(dest="spool_command", help="Spool subcommands")
    p_spool_drain = spool_sub.add_parser(
        "drain",
        parents=[parent],
        help="Re-evaluate and drain emergency spool batches",
    )
    p_spool_drain.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_spool_drain.add_argument(
        "--state-dir", default="./state", help="Directory containing emergency spool"
    )
    p_spool_drain.set_defaults(func=cmd_spool_drain)

    # 10. snapshot inspect
    p_snap = subparsers.add_parser(
        "snapshot",
        parents=[parent],
        help="Snapshot inspection and maintenance",
    )
    snap_sub = p_snap.add_subparsers(dest="snapshot_command", help="Snapshot subcommands")
    p_snap_inspect = snap_sub.add_parser(
        "inspect",
        parents=[parent],
        help="Print header fields, watermark, and checksum integrity",
    )
    p_snap_inspect.add_argument("file", help="Path to snapshot file (.aegissnap)")
    p_snap_inspect.set_defaults(func=cmd_snapshot_inspect)

    # 11. stage1 inspect
    p_stage1 = subparsers.add_parser(
        "stage1",
        parents=[parent],
        help="Stage 1 geometric index inspection",
    )
    stage1_sub = p_stage1.add_subparsers(dest="stage1_command", help="Stage 1 subcommands")
    p_stage1_inspect = stage1_sub.add_parser(
        "inspect",
        parents=[parent],
        help="Show cliques, bounds coverage, and knockout statistics",
    )
    p_stage1_inspect.add_argument("--policy", required=True, help="Path to Aegis policy file")
    p_stage1_inspect.set_defaults(func=cmd_stage1_inspect)

    return parser


def format_text_output(cmd_name: str, result: dict[str, Any]) -> str:
    """Format dictionary result into clean human-readable output when not in --json mode."""
    lines: list[str] = []
    if "error" in result:
        return f"Error: {result['error']}"

    if cmd_name == "policy":
        if result.get("valid"):
            lines.append("Policy is valid.")
            lines.append(f"  Version:          {result.get('policy_version')}")
            lines.append(f"  Policy Hash:      {result.get('policy_hash')}")
            lines.append(f"  Schema Signature: {result.get('schema_signature')}")
            lines.append(f"  Mode:             {result.get('mode')}")
            lines.append(f"  Status:           {result.get('status')}")
        else:
            lines.append("Policy validation failed:")
            for err in result.get("errors", []):
                lines.append(f"  - {err}")

    elif cmd_name == "init":
        if result.get("initialized"):
            lines.append(
                f"Storage initialized successfully for table '{result.get('table')}' "
                f"using adapter '{result.get('adapter')}'."
            )
        else:
            lines.append(f"Initialization not performed: {result.get('message')}")

    elif cmd_name == "profile":
        lines.append("Profiling complete:")
        lines.append(f"  Draft Policy:               {result.get('policy_file')}")
        lines.append(f"  Profile Report:             {result.get('report_file')}")
        lines.append(f"  Columns Classified:         {result.get('columns_classified')}")
        lines.append(f"  Proposed Cliques:           {result.get('proposed_cliques')}")
        proj_rate = result.get("projected_quarantine_rate", 0.0)
        lines.append(f"  Projected Quarantine Rate:  {proj_rate:.2%}")
        lines.append(f"  Coarsening Suggestions:     {result.get('coarsening_suggestions_count')}")

    elif cmd_name == "audit":
        lines.append("Aegis Offline Audit Results:")
        lines.append(f"  Total Candidates Evaluated: {result.get('total')}")
        lines.append(f"  Admitted:                   {result.get('admitted')}")
        lines.append(f"  Quarantined:                {result.get('quarantined')}")
        reasons = result.get("reasons", {})
        if reasons:
            lines.append("  Quarantine Reasons:")
            for reason, count in reasons.items():
                lines.append(f"    - {reason}: {count}")
        if result.get("violations"):
            lines.append("\nViolations found: quarantined rows detected.")
        else:
            lines.append("\nAudit passed: all rows compliant with policy.")

    elif cmd_name == "shadow-report":
        lines.append("Aegis Shadow Mode Report:")
        lines.append(f"  Policy Version:             {result.get('policy_version')}")
        lines.append(f"  Mode:                       {result.get('mode')}")
        lines.append(f"  k:                          {result.get('k')}")
        ov_rate = result.get("overall_projected_quarantine_rate", 0.0)
        lines.append(f"  Overall Quarantine Rate:    {ov_rate:.2%}")
        lines.append("\n  Per-QI Quarantine Rates:")
        for qi, rate in result.get("quarantine_rate_per_qi", {}).items():
            lines.append(f"    - {qi}: {rate:.2%}")
        top = result.get("top_quarantined_classes", [])
        if top:
            lines.append("\n  Top Quarantined Classes:")
            for item in top:
                lines.append(f"    - Class: {item.get('class')} | Count: {item.get('count')}")
        suggs = result.get("coarsening_suggestions", [])
        if suggs:
            lines.append("\n  Coarsening Suggestions (opt-in alternatives):")
            for s in suggs:
                lines.append(
                    f"    - Column '{s.get('column')}': {s.get('rule')} -> "
                    f"Rate: {s.get('projected_quarantine_rate', 0.0):.2%} "
                    f"(reduction: {s.get('rate_reduction', 0.0):.2%})"
                )

    elif cmd_name == "benchmark":
        lines.append("Aegis Benchmark Results:")
        lines.append(f"  Dataset:          {result.get('dataset')}")
        lines.append(f"  Rows Evaluated:   {result.get('evaluated_rows')}")
        lines.append(f"  Throughput:       {result.get('throughput_rows_per_s', 0.0):,.0f} rows/s")
        lines.append(f"  Build Time:       {result.get('build_time_s', 0.0):.4f} s")
        lines.append(f"  Latency (p50):    {result.get('latency_p50_s', 0.0) * 1000:.2f} ms")
        lines.append(f"  Latency (p95):    {result.get('latency_p95_s', 0.0) * 1000:.2f} ms")
        lines.append(f"  Latency (p99):    {result.get('latency_p99_s', 0.0) * 1000:.2f} ms")
        lines.append(f"  Trie Memory:      {result.get('trie_memory_bytes', 0) / 1024:.1f} KB")

    elif cmd_name == "inspect":
        lines.append(f"Quarantine Inspection for table '{result.get('table')}':")
        lines.append(f"  Rows Returned: {result.get('count')} (limit {result.get('limit')})")
        for idx, row in enumerate(result.get("rows", [])):
            lines.append(f"  Row {idx + 1}: {row}")

    elif cmd_name == "snapshot":
        lines.append(f"Snapshot Integrity: {result.get('integrity')}")
        if result.get("integrity") == "OK":
            lines.append(f"  Policy Hash:      {result.get('policy_hash')}")
            lines.append(f"  Schema Signature: {result.get('schema_signature')}")
            lines.append(f"  Watermark:        {result.get('watermark')}")
            lines.append(f"  Sequence:         {result.get('sequence')}")
            lines.append(f"  Classes:          {result.get('classes')}")

    elif cmd_name == "stage1":
        lines.append(f"Stage 1 Enabled: {result.get('enabled')}")
        if result.get("enabled"):
            lines.append(f"  Coverage Status: {result.get('coverage_ok')}")
            lines.append(f"  Units Count:     {result.get('units_count')}")
            lines.append(f"  Cliques:         {result.get('clique_count')}")

    else:
        for k, v in result.items():
            lines.append(f"  {k}: {v}")

    return "\n".join(lines)


def main(args: list[str] | None = None) -> int:
    """Run Aegis CLI and return standard exit code (Section 6.20).

    Exit codes:
      0: success
      1: violations found (audit) or verification failure
      2: usage error
      3: configuration error
      4: runtime failure
    """
    parser = build_parser()

    if args is None:
        args = sys.argv[1:]

    try:
        parsed_args = parser.parse_args(args)
    except SystemExit as exc:
        code = exc.code
        return int(code) if isinstance(code, int) else 2

    if not hasattr(parsed_args, "func"):
        parser.print_help()
        return 2

    setup_logging(parsed_args.log_level)

    try:
        func: Callable[[argparse.Namespace], tuple[int, dict[str, Any]]] = parsed_args.func
        exit_code, result = func(parsed_args)

        if parsed_args.json:
            print(json.dumps(result, indent=2))
        else:
            print(format_text_output(parsed_args.command, result))

        return exit_code

    except PolicyValidationError as exc:
        if getattr(parsed_args, "json", False):
            print(json.dumps({"valid": False, "errors": exc.errors, "exit_code": 1}, indent=2))
        else:
            print(f"Policy validation failed: {exc}", file=sys.stderr)
        return 1

    except FileNotFoundError as exc:
        if getattr(parsed_args, "json", False):
            print(json.dumps({"error": str(exc), "exit_code": 3}, indent=2))
        else:
            print(f"Configuration error: {exc}", file=sys.stderr)
        return 3

    except PermissionError as exc:
        if getattr(parsed_args, "json", False):
            print(json.dumps({"error": str(exc), "exit_code": 1}, indent=2))
        else:
            print(f"Authorization error: {exc}", file=sys.stderr)
        return 1

    except Exception as exc:
        if getattr(parsed_args, "json", False):
            print(json.dumps({"error": str(exc), "exit_code": 4}, indent=2))
        else:
            print(f"Runtime failure: {exc}", file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())

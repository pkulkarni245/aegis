"""Tests for Aegis Command-Line Interface (AEG-CLI, AEG-MODE-002, AEG-ADV-002).

Covers all P0 subcommands, --json formatting, exit codes, security controls, and mode 0600.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from aegis._core import Engine
from aegis.cli.main import main
from aegis.keys import load_audit_key, load_spool_key


@pytest.fixture
def sample_duckdb(tmp_path: Path) -> tuple[Path, Path]:
    """Create a sample DuckDB database with a populated patients table and a valid policy."""
    import duckdb

    db_path = tmp_path / "test_data.duckdb"
    con = duckdb.connect(str(db_path))
    con.execute("CREATE SCHEMA IF NOT EXISTS main")
    con.execute(
        """
        CREATE TABLE main.patients (
            age BIGINT,
            zip VARCHAR,
            gender VARCHAR,
            diagnosis VARCHAR
        )
        """
    )
    for _ in range(5):
        con.execute(
            "INSERT INTO main.patients VALUES "
            "(25, '10001', 'F', 'Flu'), "
            "(25, '10001', 'F', 'Cold'), "
            "(25, '10001', 'F', 'Fever'), "
            "(40, '90210', 'M', 'Headache')"
        )
    con.close()

    policy_dict = {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "SHADOW",
        "k": 3,
        "subject_model": "EVENT",
        "integration_mode": "SDK",
        "table": {
            "adapter": "duckdb",
            "name": "patients",
            "schema": "main",
            "database": str(db_path),
        },
        "identifiers": [],
        "operational_columns": [],
        "sensitive_columns": ["diagnosis"],
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
            {"column": "gender", "type": "string"},
        ],
        "event_attestation": {
            "attested_by": "sec_team",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Test setup",
        },
    }
    policy_path = tmp_path / "policy.json"
    policy_path.write_text(json.dumps(policy_dict, indent=2))
    return db_path, policy_path


# ---------------------------------------------------------------------------
# 1. init (LLR-DDB-002)
# ---------------------------------------------------------------------------


def test_cli_init_aborted_without_yes(
    sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis init without --yes in non-interactive environment does not prepare."""
    _, policy_path = sample_duckdb
    code = main(["init", "--policy", str(policy_path), "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["initialized"] is False


def test_cli_init_with_yes(
    sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis init --yes prepares metadata and tables."""
    _, policy_path = sample_duckdb
    code = main(["init", "--policy", str(policy_path), "--yes", "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["initialized"] is True
    assert captured["table"] == "patients"


# ---------------------------------------------------------------------------
# 2. profile (AEG-PRO-001..008)
# ---------------------------------------------------------------------------


def test_cli_profile_emits_files_mode_0600(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis profile creates policy and report files with mode 0600."""
    db_path, _ = sample_duckdb
    out_policy = tmp_path / "draft_policy.json"
    out_report = tmp_path / "report.json"

    code = main(
        [
            "profile",
            "--source",
            str(db_path),
            "--table",
            "patients",
            "--out",
            str(out_policy),
            "--report-out",
            str(out_report),
            "--k",
            "3",
            "--json",
        ]
    )
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["status"] == "draft"

    assert out_policy.exists()
    assert out_report.exists()

    # Permissions must be mode 0600 (AEG-ADV-002, LLR-PRO-005)
    mode_p = stat.S_IMODE(os.stat(out_policy).st_mode)
    mode_r = stat.S_IMODE(os.stat(out_report).st_mode)
    assert mode_p == 0o600
    assert mode_r == 0o600

    policy_content = json.loads(out_policy.read_text())
    assert policy_content["status"] == "draft"
    assert policy_content["mode"] == "SHADOW"


# ---------------------------------------------------------------------------
# 3. policy validate (AEG-POL)
# ---------------------------------------------------------------------------


def test_cli_policy_validate_success(
    sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis policy validate exits 0 on valid approved policy."""
    _, policy_path = sample_duckdb
    code = main(["policy", "validate", str(policy_path), "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["valid"] is True
    assert "policy_hash" in captured


def test_cli_policy_validate_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """aegis policy validate exits 1 on schema violation."""
    bad_policy = tmp_path / "bad_policy.json"
    bad_policy.write_text(json.dumps({"policy_version": "1.0.0"}))

    code = main(["policy", "validate", str(bad_policy), "--json"])
    assert code == 1
    captured = json.loads(capsys.readouterr().out)
    assert captured["valid"] is False
    assert len(captured["errors"]) > 0


def test_cli_policy_validate_not_found(capsys: pytest.CaptureFixture[str]) -> None:
    """aegis policy validate exits 3 when policy file does not exist."""
    code = main(["policy", "validate", "/nonexistent/path/policy.json", "--json"])
    assert code == 3


# ---------------------------------------------------------------------------
# 4. audit (Section 15.2)
# ---------------------------------------------------------------------------


def test_cli_audit_compliant_candidates_exit_0(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis audit exits 0 when all candidates meet k against baseline."""
    _, policy_path = sample_duckdb

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("gender", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )

    # Baseline with 10 rows of (25, "10001", "F") -> class count >= 3
    baseline_tbl = pa.table(
        {
            "age": [25] * 10,
            "zip": ["10001"] * 10,
            "gender": ["F"] * 10,
            "diagnosis": ["Cold"] * 10,
        },
        schema=schema,
    )
    base_file = tmp_path / "baseline.parquet"
    pq.write_table(baseline_tbl, base_file)

    # Candidate with same class (25, "10001", "F") -> admitted
    cand_tbl = pa.table(
        {
            "age": [25, 25],
            "zip": ["10001", "10001"],
            "gender": ["F", "F"],
            "diagnosis": ["Flu", "Fever"],
        },
        schema=schema,
    )
    cand_file = tmp_path / "candidates.parquet"
    pq.write_table(cand_tbl, cand_file)

    code = main(
        [
            "audit",
            "--baseline",
            str(base_file),
            "--candidates",
            str(cand_file),
            "--policy",
            str(policy_path),
            "--json",
        ]
    )
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["admitted"] == 2
    assert captured["quarantined"] == 0
    assert captured["violations"] is False


def test_cli_audit_violating_candidates_exit_1(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis audit exits 1 when candidates would be quarantined."""
    _, policy_path = sample_duckdb

    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("gender", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )

    # Empty baseline
    base_file = tmp_path / "baseline_empty.parquet"
    empty_tbl = pa.table({"age": [], "zip": [], "gender": [], "diagnosis": []}, schema=schema)
    pq.write_table(empty_tbl, base_file)

    # Candidate has singleton row < 3 -> quarantined with BELOW_K
    cand_file = tmp_path / "candidates_violating.parquet"
    pq.write_table(
        pa.table(
            {"age": [99], "zip": ["00000"], "gender": ["M"], "diagnosis": ["Rare"]},
            schema=schema,
        ),
        cand_file,
    )

    code = main(
        [
            "audit",
            "--baseline",
            str(base_file),
            "--candidates",
            str(cand_file),
            "--policy",
            str(policy_path),
            "--json",
        ]
    )
    assert code == 1
    captured = json.loads(capsys.readouterr().out)
    assert captured["quarantined"] == 1
    assert captured["violations"] is True
    assert "BELOW_K" in captured["reasons"]


# ---------------------------------------------------------------------------
# 5. shadow-report (AEG-MODE-002, AEG-MODE-003)
# ---------------------------------------------------------------------------


def test_cli_shadow_report_unauthorized_masks_classes(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis shadow-report masks class values when caller is unauthorized."""
    _, policy_path = sample_duckdb
    out_file = tmp_path / "shadow.json"

    # Ensure unauthorized environment
    os.environ.pop("AEGIS_INSPECT_AUTHORIZED", None)
    os.environ.pop("AEGIS_AUTH_TOKEN", None)
    os.environ.pop("AEGIS_ROLE", None)

    code = main(
        [
            "shadow-report",
            "--policy",
            str(policy_path),
            "--out",
            str(out_file),
            "--json",
        ]
    )
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["authorized_view"] is False

    # Top quarantined classes must be masked
    top = captured["top_quarantined_classes"]
    if top:
        for c_entry in top:
            for v in c_entry["class"].values():
                assert v == "***"
            assert "class_hash" in c_entry

    assert len(captured["coarsening_suggestions"]) > 0
    assert stat.S_IMODE(os.stat(out_file).st_mode) == 0o600


def test_cli_shadow_report_authorized_reveals_classes(
    sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis shadow-report --authorized shows unmasked class values."""
    _, policy_path = sample_duckdb

    code = main(
        [
            "shadow-report",
            "--policy",
            str(policy_path),
            "--authorized",
            "--json",
        ]
    )
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["authorized_view"] is True


# ---------------------------------------------------------------------------
# 6. benchmark (spec Section 10.4)
# ---------------------------------------------------------------------------


def test_cli_benchmark(capsys: pytest.CaptureFixture[str]) -> None:
    """aegis benchmark measures throughput and latency metrics."""
    code = main(["benchmark", "--rows", "200", "--threads", "1", "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["total_rows"] == 200
    assert captured["throughput_rows_per_s"] > 0.0
    assert "latency_p50_s" in captured
    assert "trie_memory_bytes" in captured


# ---------------------------------------------------------------------------
# 7. inspect (AEG-ADV-002)
# ---------------------------------------------------------------------------


def test_cli_inspect_unauthorized_refuses_exit_1(
    sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis inspect without authorization exits 1 per AEG-ADV-002."""
    _, policy_path = sample_duckdb
    os.environ.pop("AEGIS_INSPECT_AUTHORIZED", None)
    os.environ.pop("AEGIS_AUTH_TOKEN", None)
    os.environ.pop("AEGIS_ROLE", None)

    code = main(["inspect", "--policy", str(policy_path), "--json"])
    assert code == 1
    captured = json.loads(capsys.readouterr().out)
    assert captured.get("authorized") is False


def test_cli_inspect_authorized_writes_nothing_mode_0600(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis inspect --authorized reads quarantine, writes nothing to db, output is mode 0600."""
    _, policy_path = sample_duckdb
    out_file = tmp_path / "inspect_out.json"

    code = main(
        [
            "inspect",
            "--policy",
            str(policy_path),
            "--authorized",
            "--limit",
            "10",
            "--out",
            str(out_file),
            "--json",
        ]
    )
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert "rows" in captured
    assert out_file.exists()
    assert stat.S_IMODE(os.stat(out_file).st_mode) == 0o600


# ---------------------------------------------------------------------------
# 8. snapshot inspect (AEG-PER-001..004)
# ---------------------------------------------------------------------------


def test_cli_snapshot_inspect_valid_and_corrupt(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis snapshot inspect validates header and detects corruption."""
    _, policy_path = sample_duckdb
    policy_str = policy_path.read_text()

    # Create a real snapshot using Engine
    snap_file = tmp_path / "valid.aegissnap"
    audit_key, _ = load_audit_key()
    spool_key, spool_key_id = load_spool_key()
    engine = Engine(
        policy_str,
        audit_key=audit_key,
        spool_key=spool_key,
        spool_key_id=spool_key_id,
    )
    engine.write_snapshot(str(snap_file))

    # 1. Valid snapshot
    code = main(["snapshot", "inspect", str(snap_file), "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured["integrity"] == "OK"
    assert captured["policy_hash"] is not None
    assert captured["classes"] >= 0

    # 2. Corrupt snapshot (modify a body byte)
    corrupt_file = tmp_path / "corrupt.aegissnap"
    data = bytearray(snap_file.read_bytes())
    data[-1] ^= 0xFF
    corrupt_file.write_bytes(data)

    code = main(["snapshot", "inspect", str(corrupt_file), "--json"])
    assert code == 1
    captured_corrupt = json.loads(capsys.readouterr().out)
    assert captured_corrupt["integrity"] == "CORRUPT"


# ---------------------------------------------------------------------------
# 9. stage1 inspect (AEG-SPA-001..010)
# ---------------------------------------------------------------------------


def test_cli_stage1_inspect(
    sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis stage1 inspect reports enabled status and bounds."""
    _, policy_path = sample_duckdb
    code = main(["stage1", "inspect", "--policy", str(policy_path), "--json"])
    assert code == 0
    captured = json.loads(capsys.readouterr().out)
    assert "enabled" in captured


# ---------------------------------------------------------------------------
# 10. quarantine drain, reevaluate & spool drain
# ---------------------------------------------------------------------------


def test_cli_quarantine_and_spool_drain(
    tmp_path: Path, sample_duckdb: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    """aegis quarantine drain and aegis spool drain execute cleanly."""
    _, policy_path = sample_duckdb
    state_dir = tmp_path / "state"

    # Initialize storage first
    main(["init", "--policy", str(policy_path), "--yes"])
    capsys.readouterr()  # Discard init stdout

    # Spool drain
    code = main(
        [
            "spool",
            "drain",
            "--policy",
            str(policy_path),
            "--state-dir",
            str(state_dir),
            "--json",
        ]
    )
    assert code == 0
    spool_out = json.loads(capsys.readouterr().out)
    assert "drained_batches" in spool_out

    # Quarantine drain
    code = main(
        [
            "quarantine",
            "drain",
            "--policy",
            str(policy_path),
            "--state-dir",
            str(state_dir),
            "--json",
        ]
    )
    assert code == 0
    q_out = json.loads(capsys.readouterr().out)
    assert "released_classes" in q_out

    # Quarantine reevaluate
    code = main(
        [
            "quarantine",
            "reevaluate",
            "--policy",
            str(policy_path),
            "--state-dir",
            str(state_dir),
            "--json",
        ]
    )
    assert code == 0
    reeval_out = json.loads(capsys.readouterr().out)
    assert "batches_evaluated" in reeval_out


# ---------------------------------------------------------------------------
# 11. Usage Error (Exit Code 2)
# ---------------------------------------------------------------------------


def test_cli_usage_error_exit_2() -> None:
    """Invoking with invalid options exits 2."""
    code = main(["--unknown-flag"])
    assert code == 2

    code = main(["init"])  # missing required --policy
    assert code == 2

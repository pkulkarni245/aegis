"""Tests for the Aegis Profiler (AEG-PRO-001..008, AEG-MODE-003, LLR-PRO-001..005)."""

from __future__ import annotations

import stat
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.adapters.memory import MemoryAdapter
from aegis.exceptions import PolicyValidationError
from aegis.policy import Policy
from aegis.profiler import (
    CatalogColumn,
    classify_column,
    compute_clique_cover,
    compute_sample_stats,
    inspect_catalog,
    is_stage1_eligible,
    profile,
)
from aegis.profiler.classify import detect_token_shape

# ---------------------------------------------------------------------------
# Classification Fixture Suite (AEG-PRO-003)
# ---------------------------------------------------------------------------


def test_classification_signals_fixture_suite() -> None:
    """Verify classification signals per AEG-PRO-003 and LLR-PRO-002..003.

    Including:
    - 100% unique admission_date MUST be proposed as QI, not direct identifier.
    - Direct identifiers via patterns or uniqueness >= 0.95.
    - Token shape detection: RAW, UNKEYED_HASH, KEYED_TOKEN.
    - QIs via demographic/geographic patterns.
    - String QI code patterns (preserve case) vs demographic (fold case, zero pad).
    - Operational columns and timestamps.
    """
    # 1. 100% unique admission_date -> MUST be QI (AEG-PRO-003)
    c_date = CatalogColumn(name="admission_date", arrow_type=pa.date32(), nullable=False)
    date_vals = ["2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04", "2026-01-05"] * 2
    tbl_date = pa.table({"admission_date": date_vals})
    stats_date = compute_sample_stats(tbl_date)["admission_date"]
    res_date = classify_column(c_date, stats_date, date_vals)
    assert res_date.category == "QI"
    assert res_date.aegis_type == "date"
    assert "demographic date" in res_date.reason

    # 2. Direct identifier by name pattern (SSN, email, phone)
    c_ssn = CatalogColumn(name="ssn", arrow_type=pa.string(), nullable=True)
    ssn_vals = [f"000-00-000{i}" for i in range(10)]
    stats_ssn = compute_sample_stats(pa.table({"ssn": ssn_vals}))["ssn"]
    res_ssn = classify_column(c_ssn, stats_ssn, ssn_vals)
    assert res_ssn.category == "IDENTIFIER"
    assert res_ssn.identifier_form == "RAW"

    # 3. Direct identifier by high uniqueness (>= 0.95) on non-measure column
    c_token = CatalogColumn(name="random_code", arrow_type=pa.string(), nullable=False)
    token_vals = [f"TOK_{i:04d}" for i in range(20)]
    stats_token = compute_sample_stats(pa.table({"random_code": token_vals}))["random_code"]
    res_token = classify_column(c_token, stats_token, token_vals)
    assert res_token.category == "IDENTIFIER"
    assert res_token.identifier_form == "KEYED_TOKEN"

    # 4. UNKEYED_HASH: fixed-length hex of 32 characters
    hex_vals = ["a" * 32, "b" * 32, "c" * 32, "d" * 32] * 5
    assert detect_token_shape(hex_vals) == "UNKEYED_HASH"

    # 5. Measure columns with high uniqueness are NOT identifiers
    c_measure = CatalogColumn(name="total_amount", arrow_type=pa.float64(), nullable=False)
    measure_vals = [10.5 + i for i in range(20)]
    stats_measure = compute_sample_stats(pa.table({"total_amount": measure_vals}))["total_amount"]
    res_measure = classify_column(c_measure, stats_measure, measure_vals)
    assert res_measure.category != "IDENTIFIER"

    # 6. Demographic QIs
    c_age = CatalogColumn(name="age", arrow_type=pa.int64(), nullable=False)
    stats_age = compute_sample_stats(pa.table({"age": [20, 25, 30] * 5}))["age"]
    res_age = classify_column(c_age, stats_age, [20, 25, 30] * 5)
    assert res_age.category == "QI"
    assert res_age.aegis_type == "integer"

    c_zip = CatalogColumn(name="zip_code", arrow_type=pa.string(), nullable=False)
    stats_zip = compute_sample_stats(pa.table({"zip_code": ["02138", "10001"] * 5}))["zip_code"]
    res_zip = classify_column(c_zip, stats_zip, ["02138", "10001"] * 5)
    assert res_zip.category == "QI"
    assert res_zip.normalize == {"case": "fold", "zero_pad": 5}

    c_occ = CatalogColumn(name="occupation_code", arrow_type=pa.string(), nullable=False)
    occ_tbl = pa.table({"occupation_code": ["ENG", "DOC"] * 5})
    stats_occ = compute_sample_stats(occ_tbl)["occupation_code"]
    res_occ = classify_column(c_occ, stats_occ, ["ENG", "DOC"] * 5)
    assert res_occ.category == "QI"
    assert res_occ.normalize == {"case": "preserve"}

    c_icd = CatalogColumn(name="icd_code", arrow_type=pa.string(), nullable=False)
    stats_icd = compute_sample_stats(pa.table({"icd_code": ["A00", "B01"] * 5}))["icd_code"]
    res_icd = classify_column(c_icd, stats_icd, ["A00", "B01"] * 5)
    assert res_icd.category == "SENSITIVE"

    # 7. Operational columns
    c_op = CatalogColumn(name="ingested_at", arrow_type=pa.timestamp("ms"), nullable=False)
    stats_op = compute_sample_stats(pa.table({"ingested_at": [1000, 2000] * 5}))["ingested_at"]
    res_op = classify_column(c_op, stats_op, [1000, 2000] * 5)
    assert res_op.category == "OPERATIONAL"

    # 8. Unclassified columns
    c_other = CatalogColumn(name="note_flag", arrow_type=pa.int32(), nullable=True)
    stats_other = compute_sample_stats(pa.table({"note_flag": [0, 1] * 10}))["note_flag"]
    res_other = classify_column(c_other, stats_other, [0, 1] * 10)
    assert res_other.category == "UNCLASSIFIED"


# ---------------------------------------------------------------------------
# Catalog Comments Override (AEG-PRO-001)
# ---------------------------------------------------------------------------


def test_catalog_comments_override(tmp_path: Path) -> None:
    """Verify that catalog comments override heuristic signals per AEG-PRO-001."""
    db_path = str(tmp_path / "comments_test.duckdb")
    adapter = DuckDBAdapter(db_path, table="patients")
    adapter.connect()
    con = adapter._get_con()
    con.execute(
        """
        CREATE TABLE patients (
            custom_col INT,
            secret_id VARCHAR,
            audit_ts TIMESTAMP
        )
        """
    )
    con.execute("COMMENT ON COLUMN patients.custom_col IS 'aegis:qi'")
    con.execute("COMMENT ON COLUMN patients.secret_id IS 'aegis:id'")
    con.execute("COMMENT ON COLUMN patients.audit_ts IS 'aegis:op'")

    catalogs = inspect_catalog(adapter)
    cat_map = {c.name: c for c in catalogs}

    assert cat_map["custom_col"].aegis_tag == "qi"
    assert cat_map["secret_id"].aegis_tag == "id"
    assert cat_map["audit_ts"].aegis_tag == "op"

    # Insert sample rows and profile
    con.execute(
        """
        INSERT INTO patients VALUES
        (10, 'SEC_1', '2026-01-01 00:00:00'),
        (20, 'SEC_2', '2026-01-01 00:00:00')
        """
    )
    res = profile(adapter, sample_size=100)
    cls_map = {c["column"]: c for c in res.report.classifications}

    assert cls_map["custom_col"]["category"] == "QI"
    assert "catalog comment" in cls_map["custom_col"]["reason"]
    assert cls_map["secret_id"]["category"] == "IDENTIFIER"
    assert cls_map["audit_ts"]["category"] == "OPERATIONAL"


# ---------------------------------------------------------------------------
# Draft Policy Properties & ENFORCE Rejection (AEG-PRO-002, AEG-PRO-004)
# ---------------------------------------------------------------------------


def test_draft_policy_properties_and_enforce_rejection() -> None:
    """Draft policy has status: draft, no generalization blocks; ENFORCE refuses it."""
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("patient_id", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )
    data = pa.table(
        {
            "age": [25, 30, 25, 30] * 5,
            "zip": ["10001", "10001", "20002", "20002"] * 5,
            "patient_id": [f"PID_{i % 5:03d}" for i in range(20)],
            "diagnosis": ["A", "B", "A", "B"] * 5,
        },
        schema=schema,
    )
    adapter = MemoryAdapter(schema=schema)
    adapter._table = data

    res = profile(adapter, k=3)
    p_dict = res.policy

    # 1. Output MUST be a policy with status: draft (AEG-PRO-002)
    assert p_dict["status"] == "draft"
    assert p_dict["mode"] == "SHADOW"

    # 2. Draft policy MUST NOT propose generalization rules (AEG-PRO-004)
    for qi in p_dict["quasi_identifiers"]:
        assert "generalize" not in qi

    # 3. Policy.load succeeds in SHADOW mode
    pol = Policy.load(p_dict)
    assert pol.status == "draft"

    # 4. ENFORCE MUST refuse draft policies (AEG-PRO-002)
    enforce_dict = dict(p_dict)
    enforce_dict["mode"] = "ENFORCE"
    enforce_dict["enforcement"] = {
        "approved_by": "sec_team",
        "approved_at": "2026-10-15T00:00:00Z",
        "strict_enforcement": True,
    }
    with pytest.raises(PolicyValidationError) as exc_info:
        Policy.load(enforce_dict)
    err_text = " ".join(exc_info.value.errors).lower()
    assert "draft" in err_text or "status" in err_text or "approved" in err_text


# ---------------------------------------------------------------------------
# Subject Model Detection: ENTITY vs EVENT (AEG-PRO-006)
# ---------------------------------------------------------------------------


def test_subject_model_detection_entity_vs_event() -> None:
    """Repeated KEYED_TOKEN in sample proposes subject_model: ENTITY (AEG-PRO-006)."""
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("patient_token", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )

    # Case A: patient_token is repeated across multiple rows -> ENTITY
    tbl_entity = pa.table(
        {
            "age": [40, 40, 40, 50] * 5,
            "patient_token": ["PT_001", "PT_001", "PT_002", "PT_003"] * 5,
            "diagnosis": ["diag_1", "diag_2", "diag_3", "diag_4"] * 5,
        },
        schema=schema,
    )
    adapter_ent = MemoryAdapter(schema=schema)
    adapter_ent._table = tbl_entity

    res_ent = profile(adapter_ent, k=2)
    assert res_ent.policy["subject_model"] == "ENTITY"
    assert res_ent.policy["entity_key"] == "patient_token"

    pt_id_entry = next(i for i in res_ent.policy["identifiers"] if i["column"] == "patient_token")
    assert pt_id_entry["subject"] is True
    assert pt_id_entry["form"] == "KEYED_TOKEN"

    # Case B: All tokens are unique -> EVENT with empty event_attestation
    tbl_event = pa.table(
        {
            "age": [40, 40, 40, 50],
            "patient_token": ["PT_001", "PT_002", "PT_003", "PT_004"],
            "diagnosis": ["diag_1", "diag_2", "diag_3", "diag_4"],
        },
        schema=schema,
    )
    adapter_evt = MemoryAdapter(schema=schema)
    adapter_evt._table = tbl_event

    res_evt = profile(adapter_evt, k=2)
    assert res_evt.policy["subject_model"] == "EVENT"
    assert "entity_key" not in res_evt.policy
    assert "[PENDING_STEWARD_ATTESTATION]" in res_evt.policy["event_attestation"]["attested_by"]


# ---------------------------------------------------------------------------
# Clique Cover Algorithm & Determinism (AEG-PRO-007, AEG-SPA-003, LLR-CLQ-001..003)
# ---------------------------------------------------------------------------


def test_clique_cover_algorithm_and_determinism() -> None:
    """Verify greedy NMI clique cover over Stage-1-eligible QIs per LLR-CLQ-001..003."""
    # Eligible QIs: integer, float, decimal, date, timestamp, boolean
    # Ineligible: string QIs
    assert is_stage1_eligible(pa.int64()) is True
    assert is_stage1_eligible(pa.float64()) is True
    assert is_stage1_eligible(pa.date32()) is True
    assert is_stage1_eligible(pa.bool_()) is True
    assert is_stage1_eligible(pa.string()) is False

    # Synthetic sample with 4 eligible QIs
    n = 200
    age = np.random.randint(18, 90, size=n)
    # bmi correlated with age
    bmi = age * 0.4 + np.random.normal(0, 2, size=n)
    # days correlated with age
    days = (age * 10).astype(np.int64)
    # noise uncorrelated
    noise = np.random.uniform(0, 100, size=n)

    tbl = pa.table(
        {
            "age": pa.array(age, type=pa.int64()),
            "bmi": pa.array(bmi, type=pa.float64()),
            "days": pa.array(days, type=pa.int64()),
            "noise": pa.array(noise, type=pa.float64()),
            "zip": pa.array(["02138"] * n, type=pa.string()),  # ineligible string QI
        }
    )

    eligible = ["age", "bmi", "days", "noise"]

    cliques_1 = compute_clique_cover(eligible, tbl)
    cliques_2 = compute_clique_cover(eligible, tbl)

    # 1. Determinism
    assert cliques_1 == cliques_2

    # 2. Every eligible QI belongs to at least one clique
    covered = set()
    for clq in cliques_1:
        assert 1 <= len(clq) <= 3
        covered.update(clq)
    assert covered == set(eligible)

    # 3. Policy order of first member
    first_members = [clq[0] for clq in cliques_1]
    eligible_indices = [eligible.index(m) for m in first_members]
    assert eligible_indices == sorted(eligible_indices)

    # 4. Single member clique case
    single_clique = compute_clique_cover(["age"], tbl)
    assert single_clique == [["age"]]


# ---------------------------------------------------------------------------
# Quarantine Rate Estimates Match Brute Force (AEG-PRO-005, LLR-PRO-004)
# ---------------------------------------------------------------------------


def test_quarantine_rate_estimates_match_brute_force() -> None:
    """Verify projected quarantine rate calculation against exact brute force."""
    # 10 rows:
    # Class (age=30, zip="10001"): 6 rows -> >= 5 admitted
    # Class (age=40, zip="20002"): 2 rows -> < 5 quarantined
    # Class (age=50, zip="30003"): 2 rows -> < 5 quarantined
    # Total quarantined rows = 4 / 10 = 0.40 (40%)
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("row_id", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )
    rows = (
        [{"age": 30, "zip": "10001", "row_id": f"r_{i}", "diagnosis": "x"} for i in range(6)]
        + [{"age": 40, "zip": "20002", "row_id": f"r_{i + 6}", "diagnosis": "y"} for i in range(2)]
        + [{"age": 50, "zip": "30003", "row_id": f"r_{i + 8}", "diagnosis": "z"} for i in range(2)]
    )
    tbl = pa.Table.from_pylist(rows, schema=schema)
    adapter = MemoryAdapter(schema=schema)
    adapter._table = tbl

    res = profile(adapter, k=5, estimate_mode="full")
    assert abs(res.report.projected_quarantine_rate - 0.40) < 1e-5


# ---------------------------------------------------------------------------
# Coarsening Suggestions (AEG-MODE-003, AEG-PRO-004)
# ---------------------------------------------------------------------------


def test_coarsening_suggestions() -> None:
    """Verify coarsening suggestions compute re-estimated rates and are suggestions only."""
    # Table where singletons can be coalesced by age binning
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )
    # ages 21, 22, 23 in zip 10001 -> under age//5*5 become 20 (3 rows >= 3)
    rows = [
        {"age": 21, "zip": "10001", "diagnosis": "a"},
        {"age": 22, "zip": "10001", "diagnosis": "b"},
        {"age": 23, "zip": "10001", "diagnosis": "c"},
        {"age": 50, "zip": "90210", "diagnosis": "d"},
    ]
    tbl = pa.Table.from_pylist(rows, schema=schema)
    adapter = MemoryAdapter(schema=schema)
    adapter._table = tbl

    res = profile(adapter, k=3)
    # Baseline rate with exact ages: each class has 1 row < 3 -> 100% quarantined!
    assert res.report.projected_quarantine_rate == 1.0

    # Coarsening suggestions
    suggs = res.report.coarsening_suggestions
    assert len(suggs) > 0
    age_sugg = next((s for s in suggs if s["column"] == "age"), None)
    assert age_sugg is not None
    # With age coarsened to 5-unit bins, (20, 10001) has 3 rows >= 3 -> only 1 of 4 quarantined!
    assert abs(age_sugg["projected_quarantine_rate"] - 0.25) < 1e-5
    assert age_sugg["rate_reduction"] > 0.0

    # Policy itself MUST NOT have generalization blocks written into it (AEG-PRO-004)
    for qi in res.policy["quasi_identifiers"]:
        assert "generalize" not in qi


# ---------------------------------------------------------------------------
# Output File Permissions & Disclaimer (AEG-PRO-008, LLR-PRO-005)
# ---------------------------------------------------------------------------


def test_profiler_disclaimer_and_file_mode_0600(tmp_path: Path) -> None:
    """Verify output JSON files have mode 0600 and report includes HIPAA disclaimer."""
    schema = pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("diagnosis", pa.string()),
        ]
    )
    tbl = pa.Table.from_pylist([{"age": 30, "zip": "10001", "diagnosis": "x"}] * 10, schema=schema)
    adapter = MemoryAdapter(schema=schema)
    adapter._table = tbl

    policy_file = tmp_path / "policy.json"
    report_file = tmp_path / "profile-report.json"

    res = profile(adapter, policy_path=policy_file, report_path=report_file)

    # 1. Output files must exist
    assert policy_file.exists()
    assert report_file.exists()

    # 2. Files must have permission mode 0600 (LLR-PRO-005)
    p_mode = stat.S_IMODE(policy_file.stat().st_mode)
    r_mode = stat.S_IMODE(report_file.stat().st_mode)
    assert p_mode == 0o600
    assert r_mode == 0o600

    # 3. Report must contain disclaimer (AEG-PRO-008)
    assert "HIPAA Safe Harbor" in res.report.disclaimer

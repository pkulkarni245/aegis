"""Tests for policy loading, validation, hash computation, and schema signature stability.

Covers AEG-POL-001, AEG-POL-002, AEG-POL-003, AEG-POL-004, AEG-POL-005,
AEG-POL-006, AEG-POL-007, AEG-POL-008, AEG-POL-009, AEG-POL-010,
AEG-PII-001, AEG-PII-002, AEG-PII-003, AEG-SCH-003, AEG-MODE-004.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
import yaml
from aegis import _core
from aegis.exceptions import PolicyValidationError
from aegis.policy import Policy, _load_schema

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "policies"
VALID_DIR = FIXTURES_DIR / "valid"
INVALID_DIR = FIXTURES_DIR / "invalid"


def test_valid_fixtures_pass() -> None:
    """Verify valid policy fixtures (AEG-POL-001..010, AEG-MODE-004)."""
    valid_files = list(VALID_DIR.glob("*.yaml")) + list(VALID_DIR.glob("*.json"))
    assert len(valid_files) >= 5, f"Expected at least 5 valid fixtures, got {len(valid_files)}"

    schema = _load_schema()
    import jsonschema

    validator = jsonschema.Draft202012Validator(schema)

    for path in valid_files:
        # 1. Direct Python jsonschema validation
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        schema_errors = list(validator.iter_errors(data))
        assert not schema_errors, f"Schema error in {path.name}: {schema_errors}"

        # 2. Rust core validation
        json_str = json.dumps(data)
        rust_errors = _core.validate_policy(json_str)
        assert not rust_errors, f"Rust validation error in {path.name}: {rust_errors}"

        # 3. Policy.load
        policy = Policy.load(path)
        assert len(policy.policy_hash) == 64
        assert len(policy.schema_signature) == 64
        assert policy.k >= 2


def test_invalid_fixtures_fail_with_expected_error() -> None:
    """Verify all invalid policy fixtures fail and contain expected error strings (LLR-POL-004)."""
    invalid_files = list(INVALID_DIR.glob("*.yaml")) + list(INVALID_DIR.glob("*.json"))
    assert len(invalid_files) >= 10, f"Expected >= 10 invalid fixtures, got {len(invalid_files)}"

    for path in invalid_files:
        err_file = path.with_suffix(".error")
        assert err_file.exists(), f"Missing .error file for fixture {path.name}"
        expected_substr = err_file.read_text(encoding="utf-8").strip()

        with pytest.raises(PolicyValidationError) as exc_info:
            Policy.load(path)

        all_err_text = " ".join(exc_info.value.errors)
        msg = f"Fixture {path.name}: '{expected_substr}' not found in errors: {all_err_text}"
        assert expected_substr in all_err_text, msg


def test_llr_pol_004_validator_parity() -> None:
    """Verify validator parity (LLR-POL-004):

    - All valid fixtures are accepted by both Python jsonschema and Rust core.
    - All invalid fixtures are rejected by Policy.load, with at least one validator rejecting.
    - Valid and invalid fixture sets are mutually disjoint in acceptance.
    """
    schema = _load_schema()
    import jsonschema

    validator = jsonschema.Draft202012Validator(schema)

    # Valid fixtures: both accept
    for path in VALID_DIR.glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        schema_errors = list(validator.iter_errors(data))
        rust_errors = _core.validate_policy(json.dumps(data))
        assert not schema_errors, f"Valid fixture {path.name} rejected by schema"
        assert not rust_errors, f"Valid fixture {path.name} rejected by Rust core"

    # Invalid fixtures: at least one validator rejects
    for path in INVALID_DIR.glob("*.yaml"):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        schema_errors = list(validator.iter_errors(data))
        rust_errors = _core.validate_policy(json.dumps(data))
        rejected = bool(schema_errors) or bool(rust_errors)
        assert rejected, f"Invalid fixture {path.name} was accepted by both validators!"


def test_policy_hash_determinism_and_whitespace_invariance() -> None:
    """Verify policy hash (LLR-POL-002) is invariant under key ordering and whitespace."""
    valid_file = VALID_DIR / "clinical_encounters.yaml"
    data = yaml.safe_load(valid_file.read_text(encoding="utf-8"))

    # Compact JSON
    json_compact = json.dumps(data, separators=(",", ":"))
    # Pretty JSON
    json_pretty = json.dumps(data, indent=4)
    # Reverse sorted keys
    json_reversed = json.dumps(dict(reversed(list(data.items()))), indent=2)

    hash1 = _core.compute_policy_hash(json_compact)
    hash2 = _core.compute_policy_hash(json_pretty)
    hash3 = _core.compute_policy_hash(json_reversed)

    assert hash1 == hash2 == hash3
    assert len(hash1) == 64


def test_schema_signature_stability() -> None:
    """Verify schema signature (LLR-POL-003) is stable across non-structural policy changes.

    Changing k, mode, Stage 1 settings, non-anchor/non-entity identifiers,
    or quarantine settings MUST NOT change the schema signature.
    """
    valid_file = VALID_DIR / "clinical_encounters.yaml"
    base_data = yaml.safe_load(valid_file.read_text(encoding="utf-8"))
    base_policy = Policy.load(base_data)
    base_sig = base_policy.schema_signature

    # 1. Changing k
    mut_k = copy.deepcopy(base_data)
    mut_k["k"] = 10
    assert Policy.load(mut_k).schema_signature == base_sig

    # 2. Changing mode & enforcement
    mut_mode = copy.deepcopy(base_data)
    mut_mode["mode"] = "ENFORCE"
    mut_mode["enforcement"]["approved_by"] = "compliance.officer@example.org"
    mut_mode["enforcement"]["approved_at"] = "2026-10-16T12:00:00Z"
    mut_mode["enforcement"]["strict_enforcement"] = False
    assert Policy.load(mut_mode).schema_signature == base_sig

    # 3. Changing stage1 settings
    mut_stage1 = copy.deepcopy(base_data)
    mut_stage1["stage1"]["enabled"] = False
    mut_stage1["stage1"]["cliques"] = []
    assert Policy.load(mut_stage1).schema_signature == base_sig

    # 4. Changing non-anchor, non-entity identifier
    mut_id = copy.deepcopy(base_data)
    mut_id["identifiers"].append({"column": "ssn", "form": "REMOVED"})
    assert Policy.load(mut_id).schema_signature == base_sig

    # 5. Changing quarantine settings
    mut_quarantine = copy.deepcopy(base_data)
    mut_quarantine["quarantine"]["retention_days"] = 180
    assert Policy.load(mut_quarantine).schema_signature == base_sig

    # 6. Changing transaction_mode
    mut_tx = copy.deepcopy(base_data)
    mut_tx["transaction_mode"] = "ALL_OR_NOTHING"
    assert Policy.load(mut_tx).schema_signature == base_sig


def test_schema_signature_changes_on_structural_diff() -> None:
    """Verify schema signature changes when quasi-identifiers or subject model change."""
    valid_file = VALID_DIR / "clinical_encounters.yaml"
    base_data = yaml.safe_load(valid_file.read_text(encoding="utf-8"))
    base_sig = Policy.load(base_data).schema_signature

    # 1. Changing QI order
    mut_order = copy.deepcopy(base_data)
    mut_order["quasi_identifiers"] = list(reversed(mut_order["quasi_identifiers"]))
    assert Policy.load(mut_order).schema_signature != base_sig

    # 2. Changing QI type
    mut_type = copy.deepcopy(base_data)
    mut_type["quasi_identifiers"][1]["type"] = "float"  # age: integer -> float
    assert Policy.load(mut_type).schema_signature != base_sig

    # 3. Changing QI generalization
    mut_gen = copy.deepcopy(base_data)
    mut_gen["quasi_identifiers"][1]["generalize"]["bin_width"] = 10.0
    assert Policy.load(mut_gen).schema_signature != base_sig

    # 4. Changing QI normalization
    mut_norm = copy.deepcopy(base_data)
    mut_norm["quasi_identifiers"][0]["normalize"]["case"] = "preserve"
    assert Policy.load(mut_norm).schema_signature != base_sig

    # 5. Adding a QI
    mut_add = copy.deepcopy(base_data)
    mut_add["quasi_identifiers"].append({"column": "new_qi", "type": "string"})
    assert Policy.load(mut_add).schema_signature != base_sig

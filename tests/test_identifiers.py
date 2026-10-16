"""Tests for identifier checks, Luhn checksums, token formats, and scrub verification.

Covers T06 and AEG-PII-004..007.
"""

from __future__ import annotations

from typing import Any

import pyarrow as pa
import pytest
from aegis.exceptions import ScrubVerificationError
from aegis.identifiers import verify_identifiers


@pytest.fixture
def base_policy() -> dict[str, Any]:
    return {
        "policy_version": "1.0.0",
        "status": "approved",
        "table": {"adapter": "memory", "name": "test_table"},
        "integration_mode": "SDK",
        "mode": "ENFORCE",
        "enforcement": {
            "approved_by": "steward",
            "approved_at": "2026-10-16T12:00:00Z",
            "strict_enforcement": True,
        },
        "k": 5,
        "subject_model": "EVENT",
        "event_attestation": {
            "attested_by": "steward",
            "attested_at": "2026-10-16T12:00:00Z",
            "reason": "audit",
        },
        "quasi_identifiers": [{"column": "age", "type": "integer"}],
        "identifiers": [
            {
                "column": "mrn",
                "form": "KEYED_TOKEN",
                "tokenizer": "vault_v1",
                "key_custodian": "secops",
                "attested_by": "steward",
                "attested_at": "2026-10-16T12:00:00Z",
                "format": {
                    "prefix": "tok_",
                    "length": 12,
                    "alphabet": "hex",
                },
            }
        ],
        "operational_columns": [],
        "sensitive_columns": [],
    }


def test_scenario_s9_raw_ssn_raises_scrub_verification_error(base_policy: dict[str, Any]) -> None:
    """Scenario S9: Raw SSN in a column declared KEYED_TOKEN.

    Expected: ScrubVerificationError; error carries column and count only, never values.
    """
    raw_ssn = "123-45-6789"
    batch = pa.RecordBatch.from_arrays(
        [
            pa.array([25, 30], type=pa.int64()),
            pa.array(["tok_01234567", raw_ssn], type=pa.string()),
        ],
        names=["age", "mrn"],
    )

    with pytest.raises(ScrubVerificationError) as exc_info:
        verify_identifiers(base_policy, batch, enforce=True)

    err = exc_info.value
    # Must report the failing column
    assert err.column == "mrn"
    # Must list failures without exposing any data value
    err_str = str(err)
    assert raw_ssn not in err_str
    assert "tok_01234567" not in err_str
    assert "mrn" in err_str

    # Must have both format_mismatch and raw_pattern:ssn
    checks = {check: count for col, check, count in err.failures}
    assert checks.get("format_mismatch") == 1
    assert checks.get("raw_pattern:ssn") == 1


def test_false_hit_configuration(base_policy: dict[str, Any]) -> None:
    """False-hit configuration: 9-digit order numbers pass when raw_patterns excludes ssn."""
    order_policy = dict(base_policy)
    order_policy["identifiers"] = [
        {
            "column": "order_id",
            "form": "KEYED_TOKEN",
            "tokenizer": "vault_v1",
            "key_custodian": "secops",
            "attested_by": "steward",
            "attested_at": "2026-10-16T12:00:00Z",
            "format": {"regex": "^[0-9]{9}$"},
            "raw_patterns": ["email", "phone", "card"],
        }
    ]

    nine_digit_order = "123456789"
    batch = pa.RecordBatch.from_arrays(
        [
            pa.array([40], type=pa.int64()),
            pa.array([nine_digit_order], type=pa.string()),
        ],
        names=["age", "order_id"],
    )

    # Should pass cleanly because ssn check is excluded from raw_patterns
    failures = verify_identifiers(order_policy, batch, enforce=True)
    assert failures == []


def test_luhn_algorithm_credit_cards(base_policy: dict[str, Any]) -> None:
    """Card pattern check detects valid Luhn numbers and ignores invalid ones."""
    card_policy = dict(base_policy)
    card_policy["identifiers"] = [
        {
            "column": "token",
            "form": "KEYED_TOKEN",
            "tokenizer": "vault_v1",
            "key_custodian": "secops",
            "attested_by": "steward",
            "attested_at": "2026-10-16T12:00:00Z",
            "format": {"regex": "^.*$"},
            "raw_patterns": ["card"],
        }
    ]

    # Valid Luhn card: 4532 0151 1283 0366
    valid_card = "4532-0151-1283-0366"
    batch_valid = pa.RecordBatch.from_arrays(
        [
            pa.array([30], type=pa.int64()),
            pa.array([valid_card], type=pa.string()),
        ],
        names=["age", "token"],
    )

    with pytest.raises(ScrubVerificationError) as exc_info:
        verify_identifiers(card_policy, batch_valid, enforce=True)

    err = exc_info.value
    assert ("token", "raw_pattern:card", 1) in err.failures
    assert valid_card not in str(err)

    # Invalid Luhn card (check digit modified): 4532 0151 1283 0367
    invalid_card = "4532-0151-1283-0367"
    batch_invalid = pa.RecordBatch.from_arrays(
        [
            pa.array([30], type=pa.int64()),
            pa.array([invalid_card], type=pa.string()),
        ],
        names=["age", "token"],
    )
    # Passes card check because it fails Luhn checksum
    failures = verify_identifiers(card_policy, batch_invalid, enforce=True)
    assert failures == []


def test_email_and_phone_pattern_checks(base_policy: dict[str, Any]) -> None:
    """Verifies email and phone raw pattern checks."""
    policy = dict(base_policy)
    policy["identifiers"] = [
        {
            "column": "token",
            "form": "KEYED_TOKEN",
            "tokenizer": "vault_v1",
            "key_custodian": "secops",
            "attested_by": "steward",
            "attested_at": "2026-10-16T12:00:00Z",
            "format": {"regex": "^.*$"},
            "raw_patterns": ["email", "phone"],
        }
    ]

    batch = pa.RecordBatch.from_arrays(
        [
            pa.array([20, 21, 22], type=pa.int64()),
            pa.array(
                ["user@example.com", "+1 (555) 123-4567", "safe_token_value"], type=pa.string()
            ),
        ],
        names=["age", "token"],
    )

    with pytest.raises(ScrubVerificationError) as exc_info:
        verify_identifiers(policy, batch, enforce=True)

    err = exc_info.value
    assert ("token", "raw_pattern:email", 1) in err.failures
    assert ("token", "raw_pattern:phone", 1) in err.failures
    assert "user@example.com" not in str(err)
    assert "555" not in str(err)


def test_removed_column_scrub_verification(base_policy: dict[str, Any]) -> None:
    """Verifies LLR-PII-001 for REMOVED columns."""
    policy = dict(base_policy)
    policy["identifiers"] = [
        {
            "column": "ssn_col",
            "form": "REMOVED",
        }
    ]

    # 1. Lacks column -> passes
    b1 = pa.RecordBatch.from_arrays([pa.array([20])], names=["age"])
    assert verify_identifiers(policy, b1, enforce=True) == []

    # 2. Column present but all null -> passes
    b2 = pa.RecordBatch.from_arrays(
        [pa.array([20]), pa.array([None], type=pa.string())],
        names=["age", "ssn_col"],
    )
    assert verify_identifiers(policy, b2, enforce=True) == []

    # 3. Column present with non-null -> fails with removed_not_null
    b3 = pa.RecordBatch.from_arrays(
        [pa.array([20]), pa.array(["anything"], type=pa.string())],
        names=["age", "ssn_col"],
    )
    with pytest.raises(ScrubVerificationError) as exc_info:
        verify_identifiers(policy, b3, enforce=True)
    assert exc_info.value.failures == [("ssn_col", "removed_not_null", 1)]


def test_shadow_mode_returns_failures_without_raising(base_policy: dict[str, Any]) -> None:
    """In SHADOW mode (enforce=False), failures are returned for metrics without raising."""
    batch = pa.RecordBatch.from_arrays(
        [
            pa.array([25]),
            pa.array(["123-45-6789"], type=pa.string()),
        ],
        names=["age", "mrn"],
    )
    failures = verify_identifiers(base_policy, batch, enforce=False)
    assert len(failures) == 2
    assert ("mrn", "format_mismatch", 1) in failures
    assert ("mrn", "raw_pattern:ssn", 1) in failures

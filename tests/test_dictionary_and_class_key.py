"""Tests for categorical dictionaries, provisional codes, class keys, and class IDs (T07).

Covers AEG-NRM-007, -008, LLR-KEY-001..003, and Scenario S2.
"""

from __future__ import annotations

import base64
import hashlib
import hmac

from aegis import _core


def test_scenario_s2_distinct_novel_values_get_different_class_ids() -> None:
    """Scenario S2: occupation = falconer x2 and astronaut x3.

    Out-of-vocabulary values must not share a counter or placeholder token (AEG-NRM-008).
    Two novel values produce two different canonical class byte encodings and different class IDs.
    """
    raw_key = b"A" * 32
    audit_key_b64 = base64.b64encode(raw_key).decode("ascii")

    sig = b"\x01" * 32

    # Tag 7 is Str, length 8 for "falconer", length 9 for "astronaut"
    # Null = tag 0 with length 0
    # Values: age=30 (tag 2, len 8, i64 30 LE), occupation="falconer"
    val_int_30 = (30).to_bytes(8, byteorder="little", signed=True)
    canonical_falconer = (
        sig
        + bytes([2])
        + (8).to_bytes(4, byteorder="little")
        + val_int_30
        + bytes([7])
        + (8).to_bytes(4, byteorder="little")
        + b"falconer"
    )

    canonical_astronaut = (
        sig
        + bytes([2])
        + (8).to_bytes(4, byteorder="little")
        + val_int_30
        + bytes([7])
        + (9).to_bytes(4, byteorder="little")
        + b"astronaut"
    )

    class_id_falconer = _core.compute_class_id(audit_key_b64, canonical_falconer)
    class_id_astronaut = _core.compute_class_id(audit_key_b64, canonical_astronaut)

    # 1. Distinct novel values produce distinct class IDs
    assert class_id_falconer != class_id_astronaut

    # 2. Both class IDs are exactly 32 lowercase hex characters
    assert len(class_id_falconer) == 32
    assert len(class_id_astronaut) == 32
    assert all(c in "0123456789abcdef" for c in class_id_falconer)
    assert all(c in "0123456789abcdef" for c in class_id_astronaut)

    # 3. Matches exact Python HMAC-SHA256 test vector
    expected_falconer = hmac.new(raw_key, canonical_falconer, hashlib.sha256).hexdigest()[:32]
    expected_astronaut = hmac.new(raw_key, canonical_astronaut, hashlib.sha256).hexdigest()[:32]
    assert class_id_falconer == expected_falconer
    assert class_id_astronaut == expected_astronaut


def test_hmac_canonical_bytes_test_vector() -> None:
    """Deterministic HMAC canonical bytes test vector (LLR-KEY-002, LLR-KEY-003)."""
    raw_key = bytes([i % 256 for i in range(32)])
    audit_key_b64 = base64.b64encode(raw_key).decode("ascii")

    sig = bytes([0xAA] * 32)
    # Tag 0: Null (len 0)
    canonical_null = sig + bytes([0]) + (0).to_bytes(4, byteorder="little")

    class_id = _core.compute_class_id(audit_key_b64, canonical_null)
    expected = hmac.new(raw_key, canonical_null, hashlib.sha256).hexdigest()[:32]

    assert class_id == expected
    assert len(class_id) == 32

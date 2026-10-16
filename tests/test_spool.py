"""Tests for emergency spool, drain, capacity limits, encryption, tampering, and warnings.

Covers AEG-FLT-002..005 and LLR-SPL-001..005.
"""

from __future__ import annotations

import base64
import os
import secrets
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from aegis._core import Engine
from aegis.adapters.memory import MemoryAdapter
from aegis.exceptions import (
    CommitConflictError,
    CommitFailedError,
    ConfigurationError,
    SpoolError,
    SpoolFullError,
)
from aegis.gate import AegisGate
from aegis.keys import decode_key, load_audit_key, load_spool_key
from aegis.models import BatchVerdict
from aegis.policy import Policy


def _make_policy_dict(
    *,
    mode: str = "ENFORCE",
    k: int = 5,
    spool_max_mb: int = 4096,
) -> dict[str, Any]:
    return {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": mode,
        "integration_mode": "SDK",
        "table": {"name": "encounters", "adapter": "memory"},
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
        "operational_columns": ["encounter_id"],
        "sensitive_columns": [],
        "transaction_mode": "ROW_LEVEL_SPLIT",
        "all_or_nothing_action": "QUARANTINE",
        "quarantine": {
            "mode": "AUGMENTED",
            "namespace": "quarantine",
            "retention_days": 30,
        },
        "stage1": {
            "enabled": False,
            "cliques": [["age"]],
            "cross_check": {"mode": "off", "rate": 1.0},
        },
        "limits": {
            "max_memory_mb": 512,
            "spool_max_mb": spool_max_mb,
        },
    }


def _make_batch(
    ages: list[int],
    zips: list[str],
    encounter_ids: list[str] | None = None,
) -> pa.RecordBatch:
    n = len(ages)
    eids = encounter_ids or [f"EID_{i:04d}" for i in range(n)]
    return pa.RecordBatch.from_arrays(
        [
            pa.array(eids, type=pa.string()),
            pa.array(ages, type=pa.int64()),
            pa.array(zips, type=pa.string()),
        ],
        names=["encounter_id", "age", "zip"],
    )


def test_spool_encryption_roundtrip(tmp_path: Path) -> None:
    """Encryption round trip: batch written as AES-256-GCM Arrow IPC file.

    Covers AEG-FLT-002, LLR-SPL-001, LLR-SPL-002.
    """
    p_dict = _make_policy_dict()
    policy = Policy.load(p_dict)
    key_bytes = secrets.token_bytes(32)
    engine = Engine(
        policy.json_str,
        spool_key=key_bytes,
        spool_key_id="kms-key-42",
    )

    spool_dir = tmp_path / "spool"
    batch = _make_batch([30, 31, 32], ["02138", "02138", "02139"])
    out_path = engine.spool_write(str(spool_dir), batch, "batch-encrypt-001", "TEST_FAULT")

    p = Path(out_path)
    assert p.exists()
    assert p.name.endswith(".aegisspool")
    assert "batch-encrypt-001" in p.name

    # Check file permissions mode 0600
    st = os.stat(p)
    assert oct(st.st_mode & 0o777) == "0o600"

    raw_bytes = p.read_bytes()
    # Check preamble magic and version
    assert raw_bytes[:8] == b"AEGISSPL"
    assert raw_bytes[8:10] == b"\x01\x00"  # version 1 LE

    # Raw plaintext sensitive/QI values should not appear in ciphertext
    assert b"02138" not in raw_bytes[14:]
    assert b"PID_0000" not in raw_bytes[14:]

    # Decrypt and verify batch
    hdr, decrypted_batch = engine.spool_read(str(p))
    assert hdr["batch_id"] == "batch-encrypt-001"
    assert hdr["reason"] == "TEST_FAULT"
    assert hdr["rows"] == 3
    assert hdr["key_id"] == "kms-key-42"
    assert "created_at" in hdr
    assert "nonce" in hdr

    assert decrypted_batch.num_rows == 3
    assert decrypted_batch.column("age").to_pylist() == [30, 31, 32]
    assert decrypted_batch.column("zip").to_pylist() == ["02138", "02138", "02139"]


def test_spool_tamper_detection(tmp_path: Path) -> None:
    """Tamper detection: any byte alteration or key mismatch fails decryption.

    Covers AEG-FLT-002, LLR-SPL-002.
    """
    p_dict = _make_policy_dict()
    policy = Policy.load(p_dict)
    key_bytes = secrets.token_bytes(32)
    engine = Engine(policy.json_str, spool_key=key_bytes)

    spool_dir = tmp_path / "spool"
    batch = _make_batch([40], ["02138"])
    out_path = engine.spool_write(str(spool_dir), batch, "batch-tamper-001", "FAULT")
    original_bytes = Path(out_path).read_bytes()

    # 1. Ciphertext bit flip
    corrupted_cipher = bytearray(original_bytes)
    corrupted_cipher[-1] ^= 0xFF
    bad_cipher_path = tmp_path / "bad_cipher.aegisspool"
    bad_cipher_path.write_bytes(corrupted_cipher)
    with pytest.raises(SpoolError):
        engine.spool_read(str(bad_cipher_path))

    # 2. Header tampering (modify batch_id in AAD)
    corrupted_hdr = bytearray(original_bytes)
    # The header JSON starts at offset 14; flip a byte in it
    corrupted_hdr[20] ^= 0xFF
    bad_hdr_path = tmp_path / "bad_hdr.aegisspool"
    bad_hdr_path.write_bytes(corrupted_hdr)
    with pytest.raises(SpoolError):
        engine.spool_read(str(bad_hdr_path))

    # 3. Magic tampering
    bad_magic = bytearray(original_bytes)
    bad_magic[:8] = b"CORRUPTED"
    bad_magic_path = tmp_path / "bad_magic.aegisspool"
    bad_magic_path.write_bytes(bad_magic)
    with pytest.raises(SpoolError):
        engine.spool_read(str(bad_magic_path))

    # 4. Truncated file
    trunc_path = tmp_path / "trunc.aegisspool"
    trunc_path.write_bytes(original_bytes[: len(original_bytes) // 2])
    with pytest.raises(SpoolError):
        engine.spool_read(str(trunc_path))

    # 5. Decryption with wrong key
    wrong_key_engine = Engine(policy.json_str, spool_key=secrets.token_bytes(32))
    with pytest.raises(SpoolError):
        wrong_key_engine.spool_read(out_path)


def test_spool_capacity_limit_and_backpressure(tmp_path: Path) -> None:
    """Spool capacity limit raises SpoolFullError and writes nothing (AEG-FLT-005, LLR-SPL-003)."""
    # 1 MB capacity limit
    p_dict = _make_policy_dict(spool_max_mb=1)
    policy = Policy.load(p_dict)
    key_bytes = secrets.token_bytes(32)
    engine = Engine(policy.json_str, spool_key=key_bytes)

    spool_dir = tmp_path / "spool"
    spool_dir.mkdir(parents=True, exist_ok=True)

    # Each batch of 1,000 rows with 4 string/int columns is ~50KB
    big_batch = _make_batch([25] * 2000, ["02138"] * 2000)

    # Fill up spool until capacity is reached
    paths: list[str] = []
    hit_capacity = False
    for i in range(50):
        try:
            path = engine.spool_write(str(spool_dir), big_batch, f"fill-{i:03d}", "MEMORY_PRESSURE")
            paths.append(path)
        except SpoolFullError:
            hit_capacity = True
            break

    assert hit_capacity, "Expected to exceed 1 MB capacity limit"
    current_bytes = engine.spool_bytes(str(spool_dir))
    assert current_bytes <= 1024 * 1024

    # Attempting to write again must raise SpoolFullError and write nothing
    file_count_before = len(list((spool_dir / "encounters").glob("*.aegisspool")))
    with pytest.raises(SpoolFullError):
        engine.spool_write(str(spool_dir), big_batch, "overflow-batch", "FAULT")

    file_count_after = len(list((spool_dir / "encounters").glob("*.aegisspool")))
    assert file_count_before == file_count_after

    # No leftover .tmp file
    tmp_files = list((spool_dir / "encounters").glob("*.tmp"))
    assert len(tmp_files) == 0

    # Removing files frees capacity and allows writing again
    if paths:
        Path(paths[0]).unlink()
        # Small batch now fits in freed space
        small_batch = _make_batch([30], ["02138"])
        new_path = engine.spool_write(str(spool_dir), small_batch, "fits-after-delete", "FAULT")
        assert Path(new_path).exists()


def test_spool_drain_in_order_and_idempotency(tmp_path: Path) -> None:
    """Spool drain re-evaluates in arrival order and is idempotent (AEG-FLT-003, LLR-SPL-005)."""
    p_dict = _make_policy_dict(k=2)
    policy = Policy.load(p_dict)
    schema = pa.schema(
        [
            ("encounter_id", pa.string()),
            ("age", pa.int64()),
            ("zip", pa.string()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)
    state_dir = tmp_path / "state"

    with AegisGate(policy, adapter, state_dir) as gate:
        assert gate.engine is not None

        # Manually spool 3 batches in order
        b1 = _make_batch([25, 25], ["02138", "02138"])
        b2 = _make_batch([30, 30], ["02138", "02138"])
        b3 = _make_batch([35, 35], ["02138", "02138"])

        gate.engine.spool_write(str(gate.spool_dir), b1, "batch-drain-001", "FAULT")
        gate.engine.spool_write(str(gate.spool_dir), b2, "batch-drain-002", "FAULT")
        gate.engine.spool_write(str(gate.spool_dir), b3, "batch-drain-003", "FAULT")

        table_spool = gate.spool_dir / "encounters"
        assert len(list(table_spool.glob("*.aegisspool"))) == 3

        # Drain spool
        results = gate.drain_spool()
        assert len(results) == 3
        assert [r.batch_id for r in results] == [
            "batch-drain-001",
            "batch-drain-002",
            "batch-drain-003",
        ]
        assert all(r.verdict == BatchVerdict.APPROVED for r in results)

        # Spool files must be deleted after successful commit
        assert len(list(table_spool.glob("*.aegisspool"))) == 0

        # Drain again: empty, does nothing
        empty_results = gate.drain_spool()
        assert len(empty_results) == 0

        # Idempotency test: write spool file for an already-committed batch
        gate.engine.spool_write(str(gate.spool_dir), b1, "batch-drain-001", "FAULT")
        assert len(list(table_spool.glob("*.aegisspool"))) == 1

        idem_results = gate.drain_spool()
        assert len(idem_results) == 1
        assert idem_results[0].batch_id == "batch-drain-001"
        assert idem_results[0].admitted_count == 0  # not double counted!
        # File is unlinked
        assert len(list(table_spool.glob("*.aegisspool"))) == 0


def test_ephemeral_path_warning(tmp_path: Path) -> None:
    """AegisGate emits UserWarning when spool_dir is on an ephemeral path (LLR-SPL-004)."""
    p_dict = _make_policy_dict()
    policy = Policy.load(p_dict)
    schema = pa.schema(
        [
            ("encounter_id", pa.string()),
            ("age", pa.int64()),
            ("zip", pa.string()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)

    # Spool dir under /tmp should trigger warning
    ephemeral_spool = Path("/tmp/test_aegis_ephemeral_spool")
    with pytest.warns(UserWarning, match="ephemeral filesystem or under /tmp"):
        gate = AegisGate(policy, adapter, tmp_path / "state", spool_dir=ephemeral_spool)
        gate.open()
        gate.close()


def test_enforce_refuses_to_start_without_spool_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In ENFORCE mode, gate refuses to start without AEGIS_SPOOL_KEY (LLR-SPL-002)."""
    monkeypatch.delenv("AEGIS_SPOOL_KEY", raising=False)
    p_dict = _make_policy_dict(mode="ENFORCE")
    policy = Policy.load(p_dict)
    schema = pa.schema(
        [
            ("encounter_id", pa.string()),
            ("age", pa.int64()),
            ("zip", pa.string()),
        ]
    )
    adapter = MemoryAdapter(schema=schema)

    gate = AegisGate(policy, adapter, tmp_path / "state")
    with pytest.raises(ConfigurationError, match="Missing required key: AEGIS_SPOOL_KEY"):
        gate.open()


def test_shadow_mode_runs_without_spool_key_and_never_spools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In SHADOW mode, gate starts without spool key and never spools (LLR-SPL-002)."""
    monkeypatch.delenv("AEGIS_SPOOL_KEY", raising=False)
    p_dict = _make_policy_dict(mode="SHADOW")
    policy = Policy.load(p_dict)
    schema = pa.schema(
        [
            ("encounter_id", pa.string()),
            ("age", pa.int64()),
            ("zip", pa.string()),
        ]
    )

    class FailingCommitAdapter(MemoryAdapter):
        def commit(self, *args: Any, **kwargs: Any) -> Any:
            raise CommitConflictError("Simulated failure")

    adapter = FailingCommitAdapter(schema=schema)
    state_dir = tmp_path / "state"

    with AegisGate(policy, adapter, state_dir) as gate:
        b1 = _make_batch([30], ["02138"])
        # In SHADOW mode, commit failure raises CommitFailedError and does not spool
        with pytest.raises(CommitFailedError):
            gate.admit(b1, batch_id="shadow-fail")

        spool_files = list(gate.spool_dir.glob("**/*.aegisspool"))
        assert len(spool_files) == 0


def test_key_decoding_utilities(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test base64, hex, and invalid key decoding in aegis.keys."""
    raw_32 = secrets.token_bytes(32)

    # Base64
    b64_str = base64.b64encode(raw_32).decode("ascii")
    assert decode_key(b64_str, "TEST_KEY") == raw_32

    # Hex
    hex_str = raw_32.hex()
    assert decode_key(hex_str, "TEST_KEY") == raw_32

    # Invalid length (16 bytes)
    short_b64 = base64.b64encode(b"too_short").decode("ascii")
    with pytest.raises(
        ConfigurationError, match="must be valid base64 or hex decoding to exactly 32 bytes"
    ):
        decode_key(short_b64, "TEST_KEY")

    # Environment loader
    monkeypatch.setenv("AEGIS_SPOOL_KEY", b64_str)
    monkeypatch.setenv("AEGIS_SPOOL_KEY_ID", "key-99")
    k, kid = load_spool_key()
    assert k == raw_32
    assert kid == "key-99"

    monkeypatch.setenv("AEGIS_AUDIT_KEY", hex_str)
    ak, akid = load_audit_key()
    assert ak == raw_32
    assert akid == "default"

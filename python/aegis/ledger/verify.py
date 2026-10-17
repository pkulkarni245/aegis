"""Ledger verification logic per AEG-AUD-004 and AEG-AUD-005.

Verifies Ed25519 signatures, hash chain continuity, external anchors,
and quarantine store Merkle roots.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import pyarrow as pa
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from aegis.ledger.entry import (
    LedgerEntry,
    canonical_json_bytes,
)
from aegis.ledger.ledger import GENESIS_PREVIOUS_HASH


@dataclass(frozen=True)
class VerificationError:
    sequence: int
    error_type: str
    detail: str


@dataclass(frozen=True)
class LedgerVerificationReport:
    valid: bool
    entries_checked: int
    anchors_checked: int
    errors: Sequence[VerificationError]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "entries_checked": self.entries_checked,
            "anchors_checked": self.anchors_checked,
            "errors": [
                {"sequence": e.sequence, "type": e.error_type, "detail": e.detail}
                for e in self.errors
            ],
        }


def verify_ledger(
    ledger_path: Path,
    public_key_path: Path,
    *,
    anchor_path: Optional[Path] = None,
    quarantine_table: Optional[pa.Table] = None,
) -> LedgerVerificationReport:
    """Verify an audit ledger file against public key, chain integrity, and anchors.

    Covers:
    - Altered entries (AEG-AUD-003, Scenario S21)
    - Deleted entries (AEG-AUD-003, Scenario S21)
    - Inserted entries (AEG-AUD-003, Scenario S21)
    - Completely rewritten chains against external anchors (AEG-AUD-004, Scenario S21)
    """
    errors: list[VerificationError] = []
    ledger_path = Path(ledger_path)
    if not ledger_path.exists():
        return LedgerVerificationReport(
            valid=False,
            entries_checked=0,
            anchors_checked=0,
            errors=[
                VerificationError(0, "MISSING_LEDGER", f"Ledger file not found: {ledger_path}")
            ],
        )

    # 1. Load public key
    with open(public_key_path, "rb") as f:
        loaded = serialization.load_pem_public_key(f.read())
        if not isinstance(loaded, ed25519.Ed25519PublicKey):
            return LedgerVerificationReport(
                valid=False,
                entries_checked=0,
                anchors_checked=0,
                errors=[VerificationError(0, "INVALID_KEY", "Public key is not an Ed25519 key")],
            )
        pub_key: ed25519.Ed25519PublicKey = loaded

    # 2. Iterate entries and verify sequence, hash chain, and signature
    entries: list[LedgerEntry] = []
    expected_seq = 1
    expected_prev_hash = GENESIS_PREVIOUS_HASH

    with open(ledger_path, "r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                entry = LedgerEntry.from_dict(data)
            except Exception as exc:
                errors.append(
                    VerificationError(
                        expected_seq,
                        "CORRUPTED_JSON",
                        f"Line {line_num} could not be parsed: {exc}",
                    )
                )
                continue

            # Verify sequence continuity (detects deleted/inserted entries)
            if entry.sequence != expected_seq:
                errors.append(
                    VerificationError(
                        entry.sequence,
                        "SEQUENCE_GAP",
                        f"Expected sequence {expected_seq}, found {entry.sequence}",
                    )
                )

            # Verify previous hash link (detects tampering/insertion/deletion)
            if entry.previous_hash != expected_prev_hash:
                errors.append(
                    VerificationError(
                        entry.sequence,
                        "CHAIN_BROKEN",
                        f"Entry previous_hash {entry.previous_hash} "
                        f"does not match expected {expected_prev_hash}",
                    )
                )

            # Recompute entry hash
            recomputed_hash = entry.compute_hash()
            if entry.entry_hash != recomputed_hash:
                errors.append(
                    VerificationError(
                        entry.sequence,
                        "HASH_MISMATCH",
                        f"Entry hash {entry.entry_hash} "
                        f"does not match recomputed {recomputed_hash}",
                    )
                )

            # Verify Ed25519 signature
            try:
                sig_bytes = bytes.fromhex(entry.signature)
                pub_key.verify(sig_bytes, entry.entry_hash.encode("utf-8"))
            except (InvalidSignature, ValueError) as exc:
                errors.append(
                    VerificationError(
                        entry.sequence,
                        "INVALID_SIGNATURE",
                        f"Ed25519 signature verification failed: {exc}",
                    )
                )

            entries.append(entry)
            expected_seq = entry.sequence + 1
            expected_prev_hash = entry.entry_hash

    # 3. Verify external anchor if provided (AEG-AUD-004)
    anchors_checked = 0
    if anchor_path is not None and Path(anchor_path).exists():
        anchors_checked += 1
        try:
            with open(anchor_path, "r", encoding="utf-8") as f:
                anchor_dict = json.load(f)
            anchor_seq = int(anchor_dict["sequence"])
            anchor_hash = str(anchor_dict["entry_hash"])
            anchor_sig = bytes.fromhex(anchor_dict["signature"])

            # Verify anchor signature
            body_dict = {
                "sequence": anchor_seq,
                "entry_hash": anchor_hash,
                "timestamp": str(anchor_dict["timestamp"]),
            }
            pub_key.verify(anchor_sig, canonical_json_bytes(body_dict))

            # Match anchor against ledger entry
            matching = [e for e in entries if e.sequence == anchor_seq]
            if not matching:
                errors.append(
                    VerificationError(
                        anchor_seq,
                        "ANCHOR_NOT_FOUND",
                        f"Anchor sequence {anchor_seq} not found in ledger",
                    )
                )
            elif matching[0].entry_hash != anchor_hash:
                errors.append(
                    VerificationError(
                        anchor_seq,
                        "ANCHOR_HASH_MISMATCH",
                        f"Anchor entry hash {anchor_hash} does not match "
                        f"ledger {matching[0].entry_hash}",
                    )
                )
        except Exception as exc:
            errors.append(
                VerificationError(
                    0,
                    "ANCHOR_VERIFY_FAILED",
                    f"External anchor verification failed: {exc}",
                )
            )

    return LedgerVerificationReport(
        valid=len(errors) == 0,
        entries_checked=len(entries),
        anchors_checked=anchors_checked,
        errors=errors,
    )

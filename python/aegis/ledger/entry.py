"""Ledger entry structures and canonical serialization per AEG-AUD-001..003.

Implements hash chaining H_i = SHA-256(H_{i-1} || canonical(entry_i)),
Merkle root calculation for quarantined records, and Ed25519 signing.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence


def canonical_json_bytes(obj: Any) -> bytes:
    """Encode object to canonical JSON bytes (deterministic key ordering, compact)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def compute_quarantine_merkle_root(records: Sequence[tuple[str, bytes]]) -> str:
    """Compute binary Merkle tree root over (row_id, content_hash) pairs per AEG-AUD-002.

    If records is empty, returns empty string.
    Each leaf is SHA-256(row_id.encode() || b":" || content_hash).
    """
    if not records:
        return ""

    leaves: list[bytes] = []
    for row_id, content_hash in records:
        h = hashlib.sha256()
        h.update(row_id.encode("utf-8"))
        h.update(b":")
        h.update(content_hash)
        leaves.append(h.digest())

    # Build binary tree level by level
    current_level = sorted(leaves)  # Canonical sort for tree determinism
    while len(current_level) > 1:
        next_level = []
        for i in range(0, len(current_level), 2):
            left = current_level[i]
            if i + 1 < len(current_level):
                right = current_level[i + 1]
            else:
                right = left  # Duplicate last element if odd number
            h = hashlib.sha256()
            h.update(left)
            h.update(right)
            next_level.append(h.digest())
        current_level = next_level

    return current_level[0].hex()


@dataclass(frozen=True)
class LedgerEntry:
    """An immutable, cryptographically verifiable ledger entry."""

    sequence: int
    timestamp: str
    event_type: str
    batch_id: str
    policy_hash: str
    watermark_before: str
    watermark_after: str
    counts: Mapping[str, int]
    reasons: Mapping[str, int]
    quarantine_merkle_root: str
    details: Mapping[str, Any]
    previous_hash: str
    entry_hash: str
    signature: str

    def to_canonical_dict(self) -> dict[str, Any]:
        """Return dict without entry_hash and signature for hash computation."""
        d = asdict(self)
        del d["entry_hash"]
        del d["signature"]
        return d

    def compute_hash(self) -> str:
        """Compute SHA-256(previous_hash || canonical(entry))."""
        prev_bytes = self.previous_hash.encode("utf-8")
        body_bytes = canonical_json_bytes(self.to_canonical_dict())
        h = hashlib.sha256()
        h.update(prev_bytes)
        h.update(body_bytes)
        return h.hexdigest()

    def to_json_line(self) -> str:
        """Serialize full entry with hash and signature to single-line JSON."""
        return json.dumps(asdict(self), sort_keys=True)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> LedgerEntry:
        """Parse LedgerEntry from dict."""
        return cls(
            sequence=int(d["sequence"]),
            timestamp=str(d["timestamp"]),
            event_type=str(d["event_type"]),
            batch_id=str(d["batch_id"]),
            policy_hash=str(d["policy_hash"]),
            watermark_before=str(d["watermark_before"]),
            watermark_after=str(d["watermark_after"]),
            counts=dict(d.get("counts", {})),
            reasons=dict(d.get("reasons", {})),
            quarantine_merkle_root=str(d.get("quarantine_merkle_root", "")),
            details=dict(d.get("details", {})),
            previous_hash=str(d["previous_hash"]),
            entry_hash=str(d["entry_hash"]),
            signature=str(d["signature"]),
        )

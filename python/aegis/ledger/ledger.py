"""Append-only cryptographic audit ledger per AEG-AUD-001..005.

Tracks all system state transitions, signed with Ed25519 and chained via SHA-256.
"""

from __future__ import annotations

import base64
import datetime
import json
import logging
import os
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from aegis.exceptions import ConfigurationError
from aegis.ledger.entry import (
    LedgerEntry,
    canonical_json_bytes,
    compute_quarantine_merkle_root,
)

logger = logging.getLogger("aegis.ledger")

GENESIS_PREVIOUS_HASH = "0" * 64


class AuditLedger:
    """Manages append-only persistence, Ed25519 signing, and anchoring for Aegis audit events."""

    def __init__(
        self,
        ledger_path: Path,
        *,
        private_key: Optional[ed25519.Ed25519PrivateKey] = None,
        private_key_path: Optional[Path] = None,
        public_key_path: Optional[Path] = None,
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        ledger_existed = self.ledger_path.exists()

        # Initialize or load signing key
        default_key_file = self.ledger_path.parent / "ledger_signing_key.pem"
        effective_priv_path = private_key_path or default_key_file
        if private_key is not None:
            self._private_key = private_key
        elif os.environ.get("AEGIS_LEDGER_SIGNING_KEY"):
            key_raw = base64.b64decode(os.environ["AEGIS_LEDGER_SIGNING_KEY"].strip())
            self._private_key = ed25519.Ed25519PrivateKey.from_private_bytes(key_raw)
        elif effective_priv_path.exists():
            with open(effective_priv_path, "rb") as f:
                loaded_key = serialization.load_pem_private_key(f.read(), password=None)
                if not isinstance(loaded_key, ed25519.Ed25519PrivateKey):
                    raise ValueError("Loaded key is not an Ed25519 private key")
                self._private_key = loaded_key
        else:
            # Generate a new key and persist to private_key_path or default in ledger directory
            self._private_key = ed25519.Ed25519PrivateKey.generate()
            key_file = effective_priv_path
            flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
            fd = os.open(key_file, flags, 0o600)
            with open(fd, "wb") as f:
                f.write(
                    self._private_key.private_bytes(
                        encoding=serialization.Encoding.PEM,
                        format=serialization.PrivateFormat.PKCS8,
                        encryption_algorithm=serialization.NoEncryption(),
                    )
                )

        self._public_key = self._private_key.public_key()
        pub_bytes = self._public_key.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        pin_b64 = os.environ.get("AEGIS_LEDGER_PUBLIC_KEY_PIN")
        if pin_b64:
            actual_raw = self._public_key.public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            if base64.b64encode(actual_raw).decode("ascii") != pin_b64.strip():
                raise ConfigurationError(
                    "Ledger signing key does not match AEGIS_LEDGER_PUBLIC_KEY_PIN"
                )

        default_pub_file = self.ledger_path.parent / "ledger_public_key.pem"
        pub_file = public_key_path or default_pub_file
        if pub_file.exists():
            existing_pub = pub_file.read_bytes()
            if existing_pub != pub_bytes:
                if public_key_path is None and not ledger_existed and private_key is not None:
                    # Distinct ledger file in same directory initialized with explicit keypair
                    pub_file = self.ledger_path.with_name(f"{self.ledger_path.stem}_public_key.pem")
                    with open(pub_file, "wb") as f:
                        f.write(pub_bytes)
                else:
                    raise ConfigurationError(
                        f"Ledger signing key mismatch against pinned public key at {pub_file}"
                    )
        else:
            with open(pub_file, "wb") as f:
                f.write(pub_bytes)

        # Read last entry to determine next sequence and previous hash
        self.last_sequence = 0
        self.last_hash = GENESIS_PREVIOUS_HASH
        self._init_chain_state()

    def _init_chain_state(self) -> None:
        """Scan existing entries to find latest sequence and hash."""
        if not self.ledger_path.exists():
            return
        with open(self.ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    self.last_sequence = int(data["sequence"])
                    self.last_hash = str(data["entry_hash"])
                except Exception:
                    pass

    def append_entry(
        self,
        event_type: str,
        batch_id: str,
        policy_hash: str,
        watermark_before: str,
        watermark_after: str,
        counts: Mapping[str, int],
        reasons: Mapping[str, int],
        quarantine_merkle_root: str = "",
        details: Optional[Mapping[str, Any]] = None,
    ) -> LedgerEntry:
        """Sign and append a new entry to the immutable ledger."""
        if self.ledger_path.exists():
            self._init_chain_state()
        seq = self.last_sequence + 1
        ts = datetime.datetime.now(datetime.timezone.utc).isoformat()
        prev_hash = self.last_hash

        entry_draft = LedgerEntry(
            sequence=seq,
            timestamp=ts,
            event_type=event_type,
            batch_id=batch_id,
            policy_hash=policy_hash,
            watermark_before=watermark_before,
            watermark_after=watermark_after,
            counts=counts,
            reasons=reasons,
            quarantine_merkle_root=quarantine_merkle_root,
            details=details or {},
            previous_hash=prev_hash,
            entry_hash="",
            signature="",
        )

        entry_hash = entry_draft.compute_hash()
        sig_bytes = self._private_key.sign(entry_hash.encode("utf-8"))
        signature_hex = sig_bytes.hex()

        entry = LedgerEntry(
            sequence=seq,
            timestamp=ts,
            event_type=event_type,
            batch_id=batch_id,
            policy_hash=policy_hash,
            watermark_before=watermark_before,
            watermark_after=watermark_after,
            counts=counts,
            reasons=reasons,
            quarantine_merkle_root=quarantine_merkle_root,
            details=details or {},
            previous_hash=prev_hash,
            entry_hash=entry_hash,
            signature=signature_hex,
        )

        line = entry.to_json_line() + "\n"
        with open(self.ledger_path, "a", encoding="utf-8") as f:
            f.write(line)
            f.flush()

        self.last_sequence = seq
        self.last_hash = entry_hash
        return entry

    def append_batch_decision(
        self,
        batch_id: str,
        policy_hash: str,
        watermark_before: str,
        watermark_after: str,
        counts: Mapping[str, int],
        reasons: Mapping[str, int],
        quarantined_records: Sequence[tuple[str, bytes]] = (),
    ) -> LedgerEntry:
        merkle_root = compute_quarantine_merkle_root(quarantined_records)
        return self.append_entry(
            event_type="BATCH_DECISION",
            batch_id=batch_id,
            policy_hash=policy_hash,
            watermark_before=watermark_before,
            watermark_after=watermark_after,
            counts=counts,
            reasons=reasons,
            quarantine_merkle_root=merkle_root,
        )

    def append_release(
        self,
        batch_id: str,
        class_id: str,
        released_rows: int,
        policy_hash: str,
        watermark_before: str,
        watermark_after: str,
    ) -> LedgerEntry:
        return self.append_entry(
            event_type="RELEASE",
            batch_id=batch_id,
            policy_hash=policy_hash,
            watermark_before=watermark_before,
            watermark_after=watermark_after,
            counts={"released": released_rows},
            reasons={},
            details={"class_id": class_id, "released_rows": released_rows},
        )

    def append_erasure(
        self,
        batch_id: str,
        policy_hash: str,
        erasure_target: str,
        erased_count: int,
        watermark: str,
    ) -> LedgerEntry:
        return self.append_entry(
            event_type="ERASURE",
            batch_id=batch_id,
            policy_hash=policy_hash,
            watermark_before=watermark,
            watermark_after=watermark,
            counts={"erased": erased_count},
            reasons={},
            details={"erasure_target": erasure_target, "erased_count": erased_count},
        )

    def append_erosion(
        self,
        class_id: str,
        previous_count: int,
        current_count: int,
        watermark: str,
        policy_hash: str,
    ) -> LedgerEntry:
        return self.append_entry(
            event_type="EROSION",
            batch_id=f"erosion-{class_id[:16]}",
            policy_hash=policy_hash,
            watermark_before=watermark,
            watermark_after=watermark,
            counts={"previous_count": previous_count, "current_count": current_count},
            reasons={},
            details={
                "class_id": class_id,
                "previous_count": previous_count,
                "current_count": current_count,
            },
        )

    def append_foreign_write(
        self,
        watermark: str,
        inserted_rows: int,
        deleted_rows: int,
        policy_hash: str = "",
    ) -> LedgerEntry:
        return self.append_entry(
            event_type="FOREIGN_WRITE",
            batch_id=f"foreign-{watermark}",
            policy_hash=policy_hash,
            watermark_before=watermark,
            watermark_after=watermark,
            counts={"inserted": inserted_rows, "deleted": deleted_rows},
            reasons={},
            details={"inserted": inserted_rows, "deleted": deleted_rows},
        )

    def append_policy_cutover(
        self,
        old_policy_hash: str,
        new_policy_hash: str,
        watermark: str,
        approved_by: str,
    ) -> LedgerEntry:
        return self.append_entry(
            event_type="POLICY_CUTOVER",
            batch_id="policy-cutover",
            policy_hash=new_policy_hash,
            watermark_before=watermark,
            watermark_after=watermark,
            counts={},
            reasons={},
            details={
                "old_policy_hash": old_policy_hash,
                "new_policy_hash": new_policy_hash,
                "approved_by": approved_by,
            },
        )

    def append_mode_change(
        self,
        old_mode: str,
        new_mode: str,
        policy_hash: str,
        watermark: str,
    ) -> LedgerEntry:
        return self.append_entry(
            event_type="MODE_CHANGE",
            batch_id="mode-change",
            policy_hash=policy_hash,
            watermark_before=watermark,
            watermark_after=watermark,
            counts={},
            reasons={},
            details={"old_mode": old_mode, "new_mode": new_mode},
        )

    def append_scrub_refusal(
        self,
        batch_id: str,
        policy_hash: str,
        failures: Sequence[tuple[str, str, int]],
        watermark: str,
    ) -> LedgerEntry:
        # Avoid logging raw PII - store column names, forms and row indices only
        scrub_meta = [{"column": col, "form": form, "row": r} for col, form, r in failures]
        return self.append_entry(
            event_type="SCRUB_REFUSAL",
            batch_id=batch_id,
            policy_hash=policy_hash,
            watermark_before=watermark,
            watermark_after=watermark,
            counts={"refused_violations": len(failures)},
            reasons={},
            details={"failures": scrub_meta},
        )

    def anchor(self, anchor_path: Path) -> dict[str, Any]:
        """Create a signed external anchor record pointing to current chain head (AEG-AUD-004)."""
        anchor_data = {
            "sequence": self.last_sequence,
            "entry_hash": self.last_hash,
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        sig = self._private_key.sign(canonical_json_bytes(anchor_data)).hex()
        anchor_data["signature"] = sig

        anchor_path = Path(anchor_path)
        anchor_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(anchor_path, "w", encoding="utf-8") as f:
            json.dump(anchor_data, f, indent=2)

        return anchor_data

    def close(self) -> None:
        pass

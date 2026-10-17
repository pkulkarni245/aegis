"""Background snapshotter thread per AEG-PER-002, LLR-SNP-004, and AEG-PER-005.

Supports periodic, threshold-based, and graceful-shutdown snapshot persistence
with AES-256-GCM encryption at rest and file mode 0600.
"""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from aegis._core import Engine
from aegis.exceptions import SnapshotCorruptError

logger = logging.getLogger("aegis.snapshotter")

ENCRYPTED_MAGIC = b"AEGISENC"


def is_snapshot_encrypted(path: Path) -> bool:
    """Check if snapshot file begins with AES-256-GCM encryption magic header."""
    try:
        with open(path, "rb") as f:
            magic = f.read(8)
            return magic == ENCRYPTED_MAGIC
    except Exception:
        return False


def encrypt_snapshot_bytes(data: bytes, key: bytes) -> bytes:
    """Encrypt snapshot bytes using AES-256-GCM with a 12-byte random nonce (AEG-PER-005)."""
    if len(key) != 32:
        raise ValueError(f"AES-256 key must be exactly 32 bytes (got {len(key)})")
    nonce = secrets.token_bytes(12)
    aes = AESGCM(key)
    ciphertext = aes.encrypt(nonce, data, None)
    return ENCRYPTED_MAGIC + nonce + ciphertext


def decrypt_snapshot_bytes(data: bytes, key: bytes) -> bytes:
    """Decrypt snapshot bytes using AES-256-GCM (AEG-PER-005)."""
    if len(key) != 32:
        raise ValueError(f"AES-256 key must be exactly 32 bytes (got {len(key)})")
    if len(data) < 20 or data[:8] != ENCRYPTED_MAGIC:
        raise SnapshotCorruptError("Invalid encrypted snapshot format or magic header")
    nonce = data[8:20]
    ciphertext = data[20:]
    aes = AESGCM(key)
    try:
        return aes.decrypt(nonce, ciphertext, None)
    except Exception as exc:
        raise SnapshotCorruptError(f"Failed to decrypt snapshot with provided key: {exc}") from exc


class Snapshotter:
    """Manages periodic, threshold-based, and graceful-shutdown snapshot persistence."""

    def __init__(
        self,
        engine: Engine,
        snapshot_path: Path,
        *,
        interval_seconds: float = 60.0,
        every_admitted_rows: int = 100_000,
        snapshot_key: Optional[bytes] = None,
    ) -> None:
        self.engine = engine
        self.snapshot_path = snapshot_path
        self.interval_seconds = max(0.1, interval_seconds)
        self.every_admitted_rows = max(1, every_admitted_rows)
        self.snapshot_key = snapshot_key

        self._admitted_since_last: int = 0
        self._last_snapshot_time: float = time.monotonic()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()

        self.snapshot_count: int = 0
        self.failure_count: int = 0
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start background snapshot writer thread."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="aegis-snapshotter",
                daemon=True,
            )
            self._thread.start()

    def notify(self, admitted_count: int) -> None:
        """Notify the snapshotter that rows were admitted."""
        if admitted_count <= 0:
            return
        with self._lock:
            self._admitted_since_last += admitted_count
            if self._admitted_since_last >= self.every_admitted_rows:
                self._wake_event.set()

    def write_snapshot_now(self) -> bool:
        """Write a snapshot to disk immediately under thread lock.

        Returns True on success, False if write failed.
        Failures are logged and counted; they never raise (LLR-SNP-004).
        """
        with self._lock:
            try:
                self.snapshot_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                if self.snapshot_key is not None:
                    # Write plaintext to temp file, encrypt, and atomic rename with mode 0600
                    raw_tmp = self.snapshot_path.with_suffix(f".tmp_{secrets.token_hex(4)}")
                    try:
                        self.engine.write_snapshot(str(raw_tmp))
                        raw_bytes = raw_tmp.read_bytes()
                        enc_bytes = encrypt_snapshot_bytes(raw_bytes, self.snapshot_key)

                        enc_tmp = self.snapshot_path.with_suffix(f".tmp_enc_{secrets.token_hex(4)}")
                        fd = os.open(enc_tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                        with open(fd, "wb") as f:
                            f.write(enc_bytes)
                            f.flush()
                            os.fsync(f.fileno())
                        os.replace(enc_tmp, self.snapshot_path)
                    finally:
                        if raw_tmp.exists():
                            raw_tmp.unlink(missing_ok=True)
                else:
                    self.engine.write_snapshot(str(self.snapshot_path))
                    # Ensure file permissions mode 0600
                    try:
                        os.chmod(self.snapshot_path, 0o600)
                    except Exception:
                        pass

                self.snapshot_count += 1
                self._admitted_since_last = 0
                self._last_snapshot_time = time.monotonic()
                return True
            except Exception as e:
                self.failure_count += 1
                logger.warning("Snapshot write failed to %s: %s", self.snapshot_path, e)
                return False

    def _run(self) -> None:
        """Background thread loop checking interval and wake events."""
        while not self._stop_event.is_set():
            now = time.monotonic()
            elapsed = now - self._last_snapshot_time
            remaining = max(0.05, self.interval_seconds - elapsed)

            triggered = self._wake_event.wait(timeout=remaining)
            if self._stop_event.is_set():
                break

            with self._lock:
                should_write = (
                    triggered
                    or (time.monotonic() - self._last_snapshot_time >= self.interval_seconds)
                    or (self._admitted_since_last >= self.every_admitted_rows)
                )
                self._wake_event.clear()

            if should_write:
                self.write_snapshot_now()

    def stop(self) -> None:
        """Stop background snapshotter thread and write final snapshot."""
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=5.0)
            self._thread = None
        # Final snapshot on graceful shutdown (AEG-PER-002)
        self.write_snapshot_now()

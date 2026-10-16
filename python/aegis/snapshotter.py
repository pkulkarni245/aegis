"""Background snapshotter thread per AEG-PER-002 and LLR-SNP-004."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Optional

from aegis._core import Engine

logger = logging.getLogger("aegis.snapshotter")


class Snapshotter:
    """Manages periodic, threshold-based, and graceful-shutdown snapshot persistence."""

    def __init__(
        self,
        engine: Engine,
        snapshot_path: Path,
        *,
        interval_seconds: float = 60.0,
        every_admitted_rows: int = 100_000,
    ) -> None:
        self.engine = engine
        self.snapshot_path = snapshot_path
        self.interval_seconds = max(0.1, interval_seconds)
        self.every_admitted_rows = max(1, every_admitted_rows)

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
                self.engine.write_snapshot(str(self.snapshot_path))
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

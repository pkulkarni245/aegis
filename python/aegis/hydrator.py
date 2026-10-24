"""Change hydration thread and foreign-write detection per AEG-ENF-003.

Watches the adapter change feed, applies ingested and deleted rows into the engine trie,
detects commits lacking Aegis metadata as foreign writes, and tracks erosion events.
"""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Optional

from aegis.erosion import ErosionEvent

if TYPE_CHECKING:
    from aegis.gate import AegisGate

logger = logging.getLogger("aegis.hydrator")


class Hydrator:
    """Manages periodic and on-demand change hydration from the storage adapter."""

    def __init__(self, gate: AegisGate, *, period_seconds: float = 2.0) -> None:
        self.gate = gate
        self.period_seconds = max(0.1, period_seconds)
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start the background hydrator thread."""
        if not self.gate.adapter.capabilities().change_feed:
            return
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="aegis-hydrator",
            daemon=True,
        )
        self._thread.start()
        logger.info("table=%s component=hydrator event=started", self.gate.policy.table_name)

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background hydrator thread gracefully."""
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
            self._thread = None
        logger.info("table=%s component=hydrator event=stopped", self.gate.policy.table_name)

    def trigger(self) -> None:
        """Wake the hydrator immediately for on-demand execution."""
        self._wake_event.set()

    def hydrate_once(self) -> int:
        """Execute a single hydration cycle.

        Returns number of change sets processed.
        """
        if not self.gate.adapter.capabilities().change_feed:
            return 0

        with self._lock, self.gate._commit_lock:
            if not self.gate.is_open or self.gate.engine is None:
                return 0

            cols = self.gate._all_policy_columns()
            current_wm = self.gate.engine.watermark()
            changes = list(self.gate.adapter.stream_changes(current_wm, cols))
            if not changes:
                return 0

            for cs in changes:
                # AEG-ENF-003: Flag commits without Aegis metadata as foreign writes
                if cs.foreign:
                    self.gate._foreign_writes_detected += 1
                    ins_rows = cs.inserted.num_rows if cs.inserted is not None else 0
                    del_rows = cs.deleted.num_rows if cs.deleted is not None else 0
                    logger.warning(
                        "table=%s event=ForeignWriteDetected watermark=%s inserted=%d deleted=%d",
                        self.gate.policy.table_name,
                        cs.watermark,
                        ins_rows,
                        del_rows,
                    )
                    if hasattr(self.gate, "_ledger") and self.gate._ledger is not None:
                        self.gate._ledger.append_foreign_write(
                            watermark=cs.watermark,
                            inserted_rows=ins_rows,
                            deleted_rows=del_rows,
                        )

                # Apply to engine trie and capture any erosions (AEG-DEL-003)
                raw_erosions = self.gate.engine.apply_changes(cs.watermark, cs.inserted, cs.deleted)
                if raw_erosions:
                    for item in raw_erosions:
                        event = ErosionEvent(
                            class_id=str(item["class_id"]),
                            previous_count=int(str(item["previous_count"])),
                            current_count=int(str(item["current_count"])),
                            watermark=str(item["watermark"]),
                            created_at=str(item["created_at"]),
                        )
                        self.gate._record_erosion_event(event)

            return len(changes)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.hydrate_once()
            except Exception as exc:
                logger.error("Hydration cycle error: %s", exc)

            self._wake_event.wait(timeout=self.period_seconds)
            self._wake_event.clear()

"""Erosion event tracking per spec Section 6.12 (AEG-DEL-003, AEG-DEL-004).

When deletions in storage or retract() cause a class count to drop
from >= k to between 1 and k-1, an ErosionEvent is emitted to metrics,
logs, and the audit ledger.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ErosionEvent:
    """An event representing an equivalence class whose size eroded below k."""

    class_id: str
    previous_count: int
    current_count: int
    watermark: str
    created_at: str
    remediated: bool = False
    details: Optional[str] = None

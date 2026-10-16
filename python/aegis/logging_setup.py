"""Structured logging setup module re-exporting aegis.logging (Section 3 layout)."""

from __future__ import annotations

from aegis.logging import AegisLogFormatter, configure_logging, format_log_kv

__all__ = [
    "AegisLogFormatter",
    "configure_logging",
    "format_log_kv",
]

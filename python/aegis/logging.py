"""Structured logging formatter and configuration for Aegis.

Implements LLR-LOG-001 and spec Section 9.2:
- Formatter: [%(levelname)s] %(asctime)s %(message)s
- datefmt: %Y-%m-%d %H:%M:%S
- WARNING rendered as WARN
- Messages formatted as space-separated key=value pairs
"""

from __future__ import annotations

import logging
import sys
from typing import Any, Optional, TextIO


class AegisLogFormatter(logging.Formatter):
    """Custom logging formatter rendering WARNING as WARN per LLR-LOG-001 and Section 9.2."""

    def __init__(self) -> None:
        super().__init__(
            fmt="[%(levelname)s] %(asctime)s %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

    def format(self, record: logging.LogRecord) -> str:
        orig_levelname = record.levelname
        if record.levelno == logging.WARNING:
            record.levelname = "WARN"
        try:
            return super().format(record)
        finally:
            record.levelname = orig_levelname


def format_log_kv(**kwargs: Any) -> str:
    """Format kwargs as space-separated key=value pairs per spec Section 9.2."""
    items: list[str] = []
    for k, v in kwargs.items():
        if isinstance(v, float):
            items.append(f"{k}={v:.4f}")
        else:
            items.append(f"{k}={v}")
    return " ".join(items)


def configure_logging(
    level: int | str = logging.INFO,
    stream: Optional[TextIO] = None,
    logger_name: str = "aegis",
) -> logging.Handler:
    """Configure logger with AegisLogFormatter per LLR-LOG-001."""
    if isinstance(level, str):
        level = getattr(logging, level.upper(), logging.INFO)

    target_logger = logging.getLogger(logger_name)
    target_logger.setLevel(level)

    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(AegisLogFormatter())
    handler.setLevel(level)

    # Avoid duplicate handlers if called multiple times
    for existing in list(target_logger.handlers):
        if isinstance(existing.formatter, AegisLogFormatter):
            target_logger.removeHandler(existing)

    target_logger.addHandler(handler)
    return handler

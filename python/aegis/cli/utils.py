"""CLI utility functions: adapter instantiation, file reading, and security controls."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pyarrow as pa

if TYPE_CHECKING:
    import argparse

    from aegis.adapters.base import StorageAdapter
    from aegis.policy import Policy

logger = logging.getLogger("aegis.cli")


def write_file_mode_0600(path: Path | str, content: str | bytes) -> None:
    """Write file with restricted permissions mode 0600 (LLR-PRO-005, AEG-ADV-002)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(p, flags, 0o600)
    mode = "wb" if isinstance(content, bytes) else "w"
    enc = None if isinstance(content, bytes) else "utf-8"
    with open(fd, mode, encoding=enc) as f:
        f.write(content)


def adapter_from_policy(policy: Policy, **overrides: Any) -> StorageAdapter:
    """Instantiate appropriate StorageAdapter based on Policy table configuration."""
    adapter_name = policy.adapter_name.lower()
    table_conf = policy.raw.get("table", {})

    if adapter_name == "duckdb":
        from aegis.adapters.duckdb import DuckDBAdapter

        db_path = (
            overrides.get("database")
            or table_conf.get("database")
            or table_conf.get("uri")
            or ":memory:"
        )
        table = overrides.get("table") or table_conf.get("name", "data")
        schema = overrides.get("schema") or table_conf.get("schema", "main")
        return DuckDBAdapter(database=str(db_path), table=str(table), schema=str(schema))

    elif adapter_name == "memory":
        from aegis.adapters.memory import MemoryAdapter

        return MemoryAdapter()

    raise ValueError(f"Unsupported storage adapter in policy: {policy.adapter_name}")


def read_arrow_file(path_str: str | Path) -> pa.Table:
    """Read Parquet, CSV, or Arrow IPC / Feather file into a PyArrow Table."""
    path = Path(path_str)
    if not path.exists():
        raise FileNotFoundError(f"File does not exist: {path}")

    ext = path.suffix.lower()
    if ext in (".parquet", ".pq"):
        import pyarrow.parquet as pq

        return pq.read_table(path)
    elif ext in (".csv", ".txt"):
        import pyarrow.csv as pacsv

        return pacsv.read_csv(path)
    elif ext in (".arrow", ".feather", ".ipc"):
        import pyarrow.feather as feather

        return feather.read_table(path)
    else:
        # Attempt parquet first, fallback to csv
        try:
            import pyarrow.parquet as pq

            return pq.read_table(path)
        except Exception:
            import pyarrow.csv as pacsv

            return pacsv.read_csv(path)


def is_authorized(args: argparse.Namespace) -> bool:
    """Check if the current CLI caller is authorized for sensitive operations (AEG-ADV-002)."""
    if getattr(args, "authorized", False):
        return True
    if getattr(args, "auth", None) or getattr(args, "auth_token", None):
        return True
    if os.environ.get("AEGIS_INSPECT_AUTHORIZED") in ("1", "true", "yes", "TRUE"):
        return True
    if os.environ.get("AEGIS_AUTH_TOKEN"):
        return True
    role = os.environ.get("AEGIS_ROLE", "").lower()
    if role in ("admin", "steward", "security", "security_steward"):
        return True
    return False


def setup_logging(log_level: str | None) -> None:
    """Configure structured logging per spec Section 9.2 and LLR-LOG-001."""
    if not log_level:
        return
    level_num = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=level_num,
        format="[%(levelname)s] %(asctime)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

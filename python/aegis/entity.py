"""Entity hashing and bookkeeping utilities (AEG-IDX-004, LLR-ENT-001..005)."""

from __future__ import annotations

from aegis import _core


def hash_entity_token(token: str) -> int:
    """Computes the 128-bit entity ID from UTF-8 token string (LLR-ENT-001)."""
    return _core.hash_entity_token(token)

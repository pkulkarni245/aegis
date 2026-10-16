"""Aegis: Real-time k-anonymity gate preventing privacy drift."""

from __future__ import annotations

from aegis.entity import hash_entity_token
from aegis.identifiers import verify_identifiers

__version__ = "0.1.0"
__all__ = ["__version__", "hash_entity_token", "verify_identifiers"]

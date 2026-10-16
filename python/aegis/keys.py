"""Cryptographic key loading and parsing per AEG-FLT-002, AEG-AUD-003, and LLR-SPL-002."""

from __future__ import annotations

import base64
import os
from typing import Optional

from aegis.exceptions import ConfigurationError


def decode_key(key_str: str, name: str) -> bytes:
    """Decode a base64 or hex key string into exactly 32 bytes."""
    key_str = key_str.strip()
    # Try base64 first
    try:
        decoded = base64.b64decode(key_str, validate=True)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass

    # Try hex
    try:
        decoded = bytes.fromhex(key_str)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass

    # If neither yielded 32 bytes, try non-validated b64 or raise
    try:
        decoded = base64.b64decode(key_str)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass

    raise ConfigurationError(
        f"Invalid key for '{name}': must be valid base64 or hex decoding to exactly 32 bytes"
    )


def load_spool_key(
    explicit_key: Optional[bytes] = None,
    explicit_key_id: Optional[str] = None,
) -> tuple[Optional[bytes], str]:
    """Load the emergency spool key and key ID.

    Per LLR-SPL-002: Key is 32 bytes from AEGIS_SPOOL_KEY (base64 or hex),
    id from AEGIS_SPOOL_KEY_ID (defaults to 'default').
    """
    key_id = explicit_key_id or os.environ.get("AEGIS_SPOOL_KEY_ID", "default")
    if explicit_key is not None:
        if len(explicit_key) != 32:
            raise ConfigurationError(
                f"Explicit spool key must be exactly 32 bytes, got {len(explicit_key)}"
            )
        return explicit_key, key_id

    env_val = os.environ.get("AEGIS_SPOOL_KEY")
    if env_val:
        key = decode_key(env_val, "AEGIS_SPOOL_KEY")
        return key, key_id

    return None, key_id


def load_audit_key(
    explicit_key: Optional[bytes] = None,
    explicit_key_id: Optional[str] = None,
) -> tuple[Optional[bytes], str]:
    """Load the audit HMAC key and key ID.

    Per AEG-PII-007 and AEG-AUD-002: Key is 32 bytes from AEGIS_AUDIT_KEY,
    id from AEGIS_AUDIT_KEY_ID (defaults to 'default').
    """
    key_id = explicit_key_id or os.environ.get("AEGIS_AUDIT_KEY_ID", "default")
    if explicit_key is not None:
        if len(explicit_key) != 32:
            raise ConfigurationError(
                f"Explicit audit key must be exactly 32 bytes, got {len(explicit_key)}"
            )
        return explicit_key, key_id

    env_val = os.environ.get("AEGIS_AUDIT_KEY")
    if env_val:
        key = decode_key(env_val, "AEGIS_AUDIT_KEY")
        return key, key_id

    return None, key_id

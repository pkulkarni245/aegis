"""Cryptographic key loading and parsing per AEG-FLT-002, AEG-AUD-003, and LLR-SPL-002."""

from __future__ import annotations

import base64
import json
import os
import secrets
from pathlib import Path
from typing import Optional

from aegis.exceptions import ConfigurationError
from aegis.kms import EnvelopeKeyProvider, resolve_key_material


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
    *,
    kms_provider: Optional[EnvelopeKeyProvider] = None,
) -> tuple[Optional[bytes], str]:
    """Load the emergency spool key and key ID.

    Per LLR-SPL-002: Key is 32 bytes from AEGIS_SPOOL_KEY (base64, hex, or KMS envelope URI),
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
        key = resolve_key_material(
            env_val, "AEGIS_SPOOL_KEY", key_id=key_id, kms_provider=kms_provider
        )
        return key, key_id

    return None, key_id


def load_audit_key(
    explicit_key: Optional[bytes] = None,
    explicit_key_id: Optional[str] = None,
    *,
    kms_provider: Optional[EnvelopeKeyProvider] = None,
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
        key = resolve_key_material(
            env_val, "AEGIS_AUDIT_KEY", key_id=key_id, kms_provider=kms_provider
        )
        return key, key_id

    return None, key_id


def load_or_create_persistent_audit_key(
    state_dir: Path,
    *,
    explicit_key: Optional[bytes] = None,
    explicit_key_id: Optional[str] = None,
    require_env_key: bool = False,
) -> tuple[bytes, str]:
    """Load audit key from explicit/env, or persist a stable 32-byte key in state_dir."""
    key, key_id = load_audit_key(explicit_key, explicit_key_id)
    if key is not None:
        return key, key_id

    if require_env_key or os.environ.get("AEGIS_STRICT_KEYS") in ("1", "true", "TRUE"):
        raise ConfigurationError(
            "Missing required key: AEGIS_AUDIT_KEY (required when strict key policy is enabled)"
        )

    key_dir = state_dir / "keys"
    key_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    key_path = key_dir / "audit.key"
    if key_path.exists():
        raw = key_path.read_bytes()
        if len(raw) == 32:
            return raw, key_id
        return decode_key(raw.decode("utf-8"), str(key_path)), key_id

    new_key = secrets.token_bytes(32)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(key_path, flags, 0o600)
    with open(fd, "wb") as f:
        f.write(new_key)
    return new_key, key_id


def load_vault_key(
    explicit_key: Optional[bytes] = None,
    explicit_key_id: Optional[str] = None,
    *,
    kms_provider: Optional[EnvelopeKeyProvider] = None,
) -> tuple[Optional[bytes], str]:
    """Load the encrypted raw-QI vault key and key ID from AEGIS_VAULT_KEY / AEGIS_VAULT_KEY_ID."""
    key_id = explicit_key_id or os.environ.get("AEGIS_VAULT_KEY_ID", "default")
    if explicit_key is not None:
        if len(explicit_key) != 32:
            raise ConfigurationError(
                f"Explicit vault key must be exactly 32 bytes, got {len(explicit_key)}"
            )
        return explicit_key, key_id

    env_val = os.environ.get("AEGIS_VAULT_KEY")
    if env_val:
        key = resolve_key_material(
            env_val, "AEGIS_VAULT_KEY", key_id=key_id, kms_provider=kms_provider
        )
        return key, key_id

    return None, key_id


def load_vault_keyring(
    explicit_key: Optional[bytes] = None,
    explicit_key_id: Optional[str] = None,
    *,
    kms_provider: Optional[EnvelopeKeyProvider] = None,
) -> dict[str, bytes]:
    """Load full vault keyring supporting rotated key IDs via AEGIS_VAULT_KEYRING JSON."""
    ring: dict[str, bytes] = {}
    ring_json = os.environ.get("AEGIS_VAULT_KEYRING")
    if ring_json:
        try:
            parsed = json.loads(ring_json)
        except Exception as exc:
            raise ConfigurationError(f"Invalid JSON in AEGIS_VAULT_KEYRING: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ConfigurationError("AEGIS_VAULT_KEYRING must be a JSON object mapping kid -> key")
        for kid, kval in parsed.items():
            ring[str(kid)] = resolve_key_material(
                str(kval),
                f"AEGIS_VAULT_KEYRING[{kid}]",
                key_id=str(kid),
                kms_provider=kms_provider,
            )

    primary, primary_id = load_vault_key(explicit_key, explicit_key_id, kms_provider=kms_provider)
    if primary is not None:
        ring[primary_id] = primary
    return ring

"""Cloud KMS & HashiCorp Vault envelope key providers for Aegis keys.

Supports wrapping and unwrapping 32-byte Aegis keys (vault KEK, spool key,
audit key) via AWS KMS, GCP Cloud KMS, or HashiCorp Vault Transit without
forcing cloud SDK dependencies onto base ``aegis`` installations.

Envelope URI format:
    ``<scheme>:v1:<key_id>:<b64_ciphertext>``

Where ``<scheme>`` is one of ``awskms``, ``gcpkms``, or ``hcvault``.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Optional, Protocol, runtime_checkable

from aegis.exceptions import ConfigurationError

KMS_URI_PREFIXES: tuple[str, ...] = ("awskms:v1:", "gcpkms:v1:", "hcvault:v1:")


@runtime_checkable
class EnvelopeKeyProvider(Protocol):
    """Protocol for cloud KMS / Vault envelope key wrapping providers."""

    provider_name: str

    def wrap_key(self, plaintext_key: bytes, key_id: str) -> str:
        """Encrypt a 32-byte plaintext key and return a versioned envelope URI."""
        ...

    def unwrap_key(self, wrapped_uri: str, key_id: str) -> bytes:
        """Decrypt a versioned envelope URI and return exactly 32 key bytes."""
        ...


def _parse_envelope_uri(wrapped_uri: str, expected_scheme: str, expected_key_id: str) -> bytes:
    parts = wrapped_uri.strip().split(":", 3)
    if len(parts) != 4:
        raise ConfigurationError(
            f"Malformed KMS envelope URI: expected '{expected_scheme}:v1:<key_id>:<b64>'"
        )
    scheme, version, uri_key_id, payload_b64 = parts
    if scheme != expected_scheme or version != "v1":
        raise ConfigurationError(
            "Envelope URI scheme/version mismatch: "
            f"expected '{expected_scheme}:v1', got '{scheme}:{version}'"
        )
    if uri_key_id != expected_key_id:
        raise ConfigurationError(
            f"Envelope URI key_id mismatch: expected '{expected_key_id}', got '{uri_key_id}'"
        )
    try:
        return base64.b64decode(payload_b64, validate=True)
    except Exception as exc:
        raise ConfigurationError(f"Invalid base64 ciphertext in KMS envelope URI: {exc}") from exc


def _validate_plaintext_key(key: bytes, context: str) -> bytes:
    if len(key) != 32:
        raise ConfigurationError(f"{context} must be exactly 32 bytes, got {len(key)}")
    return key


class AwsKmsEnvelopeProvider:
    """Envelope provider backed by AWS KMS ``Encrypt`` / ``Decrypt``."""

    provider_name = "aws"

    def __init__(
        self,
        kms_key_id: str,
        *,
        region_name: Optional[str] = None,
        kms_client: Any | None = None,
    ) -> None:
        if not kms_key_id:
            raise ConfigurationError("AwsKmsEnvelopeProvider requires a non-empty kms_key_id")
        self.kms_key_id = kms_key_id
        self.region_name = region_name
        self._client = kms_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import boto3
        except ImportError as exc:
            raise ConfigurationError(
                "boto3 is required for AwsKmsEnvelopeProvider; install aegis-privacy-gate[aws]"
            ) from exc
        kwargs: dict[str, Any] = {}
        if self.region_name:
            kwargs["region_name"] = self.region_name
        self._client = boto3.client("kms", **kwargs)
        return self._client

    def wrap_key(self, plaintext_key: bytes, key_id: str) -> str:
        _validate_plaintext_key(plaintext_key, "Plaintext key")
        client = self._get_client()
        resp = client.encrypt(
            KeyId=self.kms_key_id,
            Plaintext=plaintext_key,
            EncryptionContext={"aegis_key_id": key_id},
        )
        blob = bytes(resp["CiphertextBlob"])
        return f"awskms:v1:{key_id}:{base64.b64encode(blob).decode('ascii')}"

    def unwrap_key(self, wrapped_uri: str, key_id: str) -> bytes:
        blob = _parse_envelope_uri(wrapped_uri, "awskms", key_id)
        client = self._get_client()
        try:
            resp = client.decrypt(
                CiphertextBlob=blob,
                EncryptionContext={"aegis_key_id": key_id},
            )
        except Exception as exc:
            raise ConfigurationError(
                f"AWS KMS decrypt failed for key_id '{key_id}': {exc}"
            ) from exc
        return _validate_plaintext_key(bytes(resp["Plaintext"]), "Unwrapped AWS KMS key")


class GcpKmsEnvelopeProvider:
    """Envelope provider backed by GCP Cloud KMS ``encrypt`` / ``decrypt``."""

    provider_name = "gcp"

    def __init__(
        self,
        crypto_key_name: str,
        *,
        kms_client: Any | None = None,
    ) -> None:
        if not crypto_key_name:
            raise ConfigurationError("GcpKmsEnvelopeProvider requires a non-empty crypto_key_name")
        self.crypto_key_name = crypto_key_name
        self._client = kms_client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from google.cloud import kms
        except ImportError as exc:
            raise ConfigurationError(
                "google-cloud-kms is required for GcpKmsEnvelopeProvider; "
                "install aegis-privacy-gate[gcp]"
            ) from exc
        self._client = kms.KeyManagementServiceClient()
        return self._client

    def wrap_key(self, plaintext_key: bytes, key_id: str) -> str:
        _validate_plaintext_key(plaintext_key, "Plaintext key")
        client = self._get_client()
        resp = client.encrypt(
            request={
                "name": self.crypto_key_name,
                "plaintext": plaintext_key,
                "additional_authenticated_data": key_id.encode("utf-8"),
            }
        )
        blob = bytes(resp.ciphertext)
        return f"gcpkms:v1:{key_id}:{base64.b64encode(blob).decode('ascii')}"

    def unwrap_key(self, wrapped_uri: str, key_id: str) -> bytes:
        blob = _parse_envelope_uri(wrapped_uri, "gcpkms", key_id)
        client = self._get_client()
        try:
            resp = client.decrypt(
                request={
                    "name": self.crypto_key_name,
                    "ciphertext": blob,
                    "additional_authenticated_data": key_id.encode("utf-8"),
                }
            )
        except Exception as exc:
            raise ConfigurationError(
                f"GCP KMS decrypt failed for key_id '{key_id}': {exc}"
            ) from exc
        return _validate_plaintext_key(bytes(resp.plaintext), "Unwrapped GCP KMS key")


def _default_vault_http_post(
    url: str, payload: dict[str, Any], headers: dict[str, str]
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ConfigurationError("Unexpected non-JSON-object response from Vault Transit")
            return parsed
    except urllib.error.HTTPError as exc:
        raise ConfigurationError(f"Vault Transit HTTP {exc.code}: {exc.reason}") from exc
    except Exception as exc:
        raise ConfigurationError(f"Vault Transit request failed: {exc}") from exc


class HashiCorpVaultTransitProvider:
    """Zero-dependency HTTP envelope provider for HashiCorp Vault Transit Engine."""

    provider_name = "vault"

    def __init__(
        self,
        vault_addr: str,
        transit_key: str,
        *,
        token: Optional[str] = None,
        mount_point: str = "transit",
        http_transport: Optional[
            Callable[[str, dict[str, Any], dict[str, str]], dict[str, Any]]
        ] = None,
    ) -> None:
        if not vault_addr or not transit_key:
            raise ConfigurationError(
                "HashiCorpVaultTransitProvider requires vault_addr and transit_key"
            )
        self.vault_addr = vault_addr.rstrip("/")
        self.transit_key = transit_key
        self.token = (
            token or os.environ.get("AEGIS_VAULT_TOKEN") or os.environ.get("VAULT_TOKEN", "")
        )
        self.mount_point = mount_point.strip("/")
        self._post = http_transport or _default_vault_http_post

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-Vault-Token"] = self.token
        return headers

    def wrap_key(self, plaintext_key: bytes, key_id: str) -> str:
        _validate_plaintext_key(plaintext_key, "Plaintext key")
        url = f"{self.vault_addr}/v1/{self.mount_point}/encrypt/{self.transit_key}"
        payload = {
            "plaintext": base64.b64encode(plaintext_key).decode("ascii"),
            "context": base64.b64encode(key_id.encode("utf-8")).decode("ascii"),
        }
        resp = self._post(url, payload, self._headers())
        ct = str(resp.get("data", {}).get("ciphertext", ""))
        if not ct:
            raise ConfigurationError("Vault Transit encrypt response missing data.ciphertext")
        ct_b64 = base64.b64encode(ct.encode("utf-8")).decode("ascii")
        return f"hcvault:v1:{key_id}:{ct_b64}"

    def unwrap_key(self, wrapped_uri: str, key_id: str) -> bytes:
        ct_bytes = _parse_envelope_uri(wrapped_uri, "hcvault", key_id)
        ct_str = ct_bytes.decode("utf-8")
        url = f"{self.vault_addr}/v1/{self.mount_point}/decrypt/{self.transit_key}"
        payload = {
            "ciphertext": ct_str,
            "context": base64.b64encode(key_id.encode("utf-8")).decode("ascii"),
        }
        try:
            resp = self._post(url, payload, self._headers())
            pt_b64 = str(resp.get("data", {}).get("plaintext", ""))
            plaintext = base64.b64decode(pt_b64, validate=True)
        except Exception as exc:
            raise ConfigurationError(
                f"Vault Transit decrypt failed for key_id '{key_id}': {exc}"
            ) from exc
        return _validate_plaintext_key(plaintext, "Unwrapped Vault Transit key")


def build_env_kms_provider() -> Optional[EnvelopeKeyProvider]:
    """Instantiate an envelope KMS provider from ``AEGIS_KMS_PROVIDER`` env vars."""
    provider = os.environ.get("AEGIS_KMS_PROVIDER", "").strip().lower()
    if not provider:
        return None
    if provider == "aws":
        return AwsKmsEnvelopeProvider(
            kms_key_id=os.environ.get("AEGIS_AWS_KMS_KEY_ID", ""),
            region_name=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION"),
        )
    if provider == "gcp":
        return GcpKmsEnvelopeProvider(
            crypto_key_name=os.environ.get("AEGIS_GCP_KMS_KEY_NAME", ""),
        )
    if provider == "vault":
        return HashiCorpVaultTransitProvider(
            vault_addr=os.environ.get("AEGIS_VAULT_ADDR") or os.environ.get("VAULT_ADDR", ""),
            transit_key=os.environ.get("AEGIS_VAULT_TRANSIT_KEY", ""),
            token=os.environ.get("AEGIS_VAULT_TOKEN") or os.environ.get("VAULT_TOKEN"),
            mount_point=os.environ.get("AEGIS_VAULT_TRANSIT_MOUNT", "transit"),
        )
    raise ConfigurationError(
        f"Unsupported AEGIS_KMS_PROVIDER '{provider}': expected one of aws, gcp, vault"
    )


def resolve_key_material(
    raw_str: str,
    name: str,
    *,
    key_id: str = "default",
    kms_provider: Optional[EnvelopeKeyProvider] = None,
) -> bytes:
    """Resolve either a KMS envelope URI or a raw base64/hex 32-byte key."""
    stripped = raw_str.strip()
    if stripped.startswith(KMS_URI_PREFIXES):
        provider = kms_provider or build_env_kms_provider()
        if provider is None:
            raise ConfigurationError(
                f"Key '{name}' uses KMS envelope URI but no kms_provider or "
                "AEGIS_KMS_PROVIDER is configured"
            )
        return provider.unwrap_key(stripped, key_id)

    from aegis.keys import decode_key

    return decode_key(stripped, name)

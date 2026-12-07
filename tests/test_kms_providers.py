"""Unit tests for Cloud KMS & HashiCorp Vault Transit envelope providers."""

from __future__ import annotations

import base64
import json
import os
from types import SimpleNamespace
from typing import Any

import pytest
from aegis.exceptions import ConfigurationError
from aegis.keys import load_vault_key, load_vault_keyring
from aegis.kms import (
    AwsKmsEnvelopeProvider,
    GcpKmsEnvelopeProvider,
    HashiCorpVaultTransitProvider,
    resolve_key_material,
)


class _FakeAwsKmsClient:
    def encrypt(
        self, *, KeyId: str, Plaintext: bytes, EncryptionContext: dict[str, str]
    ) -> dict[str, bytes]:
        payload = json.dumps(
            {
                "k": KeyId,
                "ctx": EncryptionContext,
                "pt": base64.b64encode(Plaintext).decode("ascii"),
            }
        ).encode("utf-8")
        return {"CiphertextBlob": payload}

    def decrypt(
        self, *, CiphertextBlob: bytes, EncryptionContext: dict[str, str]
    ) -> dict[str, bytes]:
        data = json.loads(CiphertextBlob.decode("utf-8"))
        if data["ctx"] != EncryptionContext:
            raise ValueError("InvalidCiphertextException: EncryptionContext mismatch")
        return {"Plaintext": base64.b64decode(data["pt"])}


class _FakeGcpKmsClient:
    def encrypt(self, *, request: dict[str, Any]) -> Any:
        payload = json.dumps(
            {
                "name": request["name"],
                "aad": base64.b64encode(request["additional_authenticated_data"]).decode("ascii"),
                "pt": base64.b64encode(request["plaintext"]).decode("ascii"),
            }
        ).encode("utf-8")
        return SimpleNamespace(ciphertext=payload)

    def decrypt(self, *, request: dict[str, Any]) -> Any:
        data = json.loads(request["ciphertext"].decode("utf-8"))
        req_aad = base64.b64encode(request["additional_authenticated_data"]).decode("ascii")
        if data["aad"] != req_aad or data["name"] != request["name"]:
            raise ValueError("GCP KMS AAD mismatch")
        return SimpleNamespace(plaintext=base64.b64decode(data["pt"]))


def _fake_vault_transport(
    url: str, payload: dict[str, Any], headers: dict[str, str]
) -> dict[str, Any]:
    assert headers.get("X-Vault-Token") == "s.test-token"
    if "/encrypt/" in url:
        blob = json.dumps({"pt": payload["plaintext"], "ctx": payload["context"]})
        return {"data": {"ciphertext": f"vault:v1:{base64.b64encode(blob.encode()).decode()}"}}
    if "/decrypt/" in url:
        raw = payload["ciphertext"].split("vault:v1:", 1)[1]
        data = json.loads(base64.b64decode(raw).decode("utf-8"))
        if data["ctx"] != payload["context"]:
            raise ValueError("Vault Transit context mismatch")
        return {"data": {"plaintext": data["pt"]}}
    raise AssertionError(f"Unexpected URL {url}")


def test_aws_kms_wrap_unwrap_and_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = AwsKmsEnvelopeProvider(
        "arn:aws:kms:us-east-1:111:key/abc", kms_client=_FakeAwsKmsClient()
    )
    raw_key = os.urandom(32)
    uri = provider.wrap_key(raw_key, "kek-2026-q4")
    assert uri.startswith("awskms:v1:kek-2026-q4:")
    assert provider.unwrap_key(uri, "kek-2026-q4") == raw_key

    with pytest.raises(ConfigurationError, match="key_id mismatch"):
        provider.unwrap_key(uri, "other-kid")

    monkeypatch.setenv("AEGIS_VAULT_KEY", uri)
    monkeypatch.setenv("AEGIS_VAULT_KEY_ID", "kek-2026-q4")
    loaded, kid = load_vault_key(kms_provider=provider)
    assert loaded == raw_key
    assert kid == "kek-2026-q4"


def test_gcp_kms_wrap_unwrap_and_keyring(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = GcpKmsEnvelopeProvider(
        "projects/p/locations/global/keyRings/r/cryptoKeys/k",
        kms_client=_FakeGcpKmsClient(),
    )
    k1 = os.urandom(32)
    k2 = os.urandom(32)
    uri1 = provider.wrap_key(k1, "k1")
    uri2 = provider.wrap_key(k2, "k2")
    assert uri1.startswith("gcpkms:v1:k1:")

    monkeypatch.delenv("AEGIS_VAULT_KEY", raising=False)
    monkeypatch.setenv("AEGIS_VAULT_KEYRING", json.dumps({"k1": uri1, "k2": uri2}))
    ring = load_vault_keyring(kms_provider=provider)
    assert ring == {"k1": k1, "k2": k2}


def test_hashicorp_vault_transit_wrap_unwrap() -> None:
    provider = HashiCorpVaultTransitProvider(
        "https://vault.internal:8200",
        "aegis-kek",
        token="s.test-token",
        http_transport=_fake_vault_transport,
    )
    raw_key = os.urandom(32)
    uri = provider.wrap_key(raw_key, "vault-kid")
    assert uri.startswith("hcvault:v1:vault-kid:")
    assert (
        resolve_key_material(uri, "AEGIS_VAULT_KEY", key_id="vault-kid", kms_provider=provider)
        == raw_key
    )

    with pytest.raises(ConfigurationError):
        resolve_key_material(uri, "AEGIS_VAULT_KEY", key_id="vault-kid", kms_provider=None)

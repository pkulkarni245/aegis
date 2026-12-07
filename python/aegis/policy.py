"""Policy loader and validation for Aegis."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from aegis import _core
from aegis.exceptions import PolicyValidationError

_BUNDLED_SCHEMA_PATH = Path(__file__).resolve().parent / "schemas" / "aegis-policy.schema.json"
_SCHEMA_PATH = (
    _BUNDLED_SCHEMA_PATH
    if _BUNDLED_SCHEMA_PATH.exists()
    else Path(__file__).resolve().parent.parent.parent / "schemas" / "aegis-policy.schema.json"
)


def _load_schema() -> dict[str, Any]:
    path = _BUNDLED_SCHEMA_PATH if _BUNDLED_SCHEMA_PATH.exists() else _SCHEMA_PATH
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)  # type: ignore[no-any-return]


class Policy:
    """Aegis Policy definition, wrapping parsed configuration and cryptographic identifiers."""

    def __init__(self, raw: dict[str, Any], json_str: str) -> None:
        self._raw = raw
        self._json_str = json_str
        self._policy_hash: str = _core.compute_policy_hash(json_str)
        self._schema_signature: str = _core.compute_schema_signature(json_str)

    @property
    def raw(self) -> dict[str, Any]:
        return self._raw

    @property
    def json_str(self) -> str:
        return self._json_str

    @property
    def policy_hash(self) -> str:
        return self._policy_hash

    @property
    def schema_signature(self) -> str:
        return self._schema_signature

    @property
    def policy_version(self) -> str:
        return str(self._raw["policy_version"])

    @property
    def status(self) -> str:
        return str(self._raw["status"])

    @property
    def mode(self) -> str:
        return str(self._raw["mode"])

    @property
    def k(self) -> int:
        return int(self._raw["k"])

    @property
    def subject_model(self) -> str:
        return str(self._raw["subject_model"])

    @property
    def entity_key(self) -> str | None:
        val = self._raw.get("entity_key")
        return str(val) if val is not None else None

    @property
    def table_name(self) -> str:
        return str(self._raw["table"]["name"])

    @property
    def adapter_name(self) -> str:
        return str(self._raw["table"]["adapter"])

    @property
    def quasi_identifiers(self) -> list[dict[str, Any]]:
        return list(self._raw.get("quasi_identifiers", []))

    @property
    def identifiers(self) -> list[dict[str, Any]]:
        return list(self._raw.get("identifiers", []))

    @property
    def operational_columns(self) -> list[str]:
        return list(self._raw.get("operational_columns", []))

    @property
    def sensitive_columns(self) -> list[str]:
        return list(self._raw.get("sensitive_columns", []))

    @property
    def stage1_enabled(self) -> bool:
        return bool(self._raw.get("stage1", {}).get("enabled", False))

    @property
    def provenance(self) -> dict[str, Any] | None:
        val = self._raw.get("provenance")
        return dict(val) if isinstance(val, dict) else None

    @property
    def burst(self) -> dict[str, Any] | None:
        val = self._raw.get("burst")
        return dict(val) if isinstance(val, dict) else None

    @classmethod
    def load(cls, path_or_str: str | Path | dict[str, Any]) -> Policy:
        """Load and validate policy from a file path, YAML/JSON string, or dictionary."""
        raw_data: dict[str, Any]
        if isinstance(path_or_str, dict):
            raw_data = path_or_str
        else:
            is_file = isinstance(path_or_str, Path) or (
                "\n" not in str(path_or_str) and Path(str(path_or_str)).exists()
            )
            if is_file:
                path = Path(path_or_str)
                text = path.read_text(encoding="utf-8")
                raw_data = yaml.safe_load(text)
            else:
                raw_data = yaml.safe_load(str(path_or_str))

        if not isinstance(raw_data, dict):
            raise PolicyValidationError(["Policy must be a JSON/YAML mapping object"])

        # 1. JSON Schema validation
        schema = _load_schema()
        validator = jsonschema.Draft202012Validator(schema)
        schema_errors = [
            f"{'/'.join(str(p) for p in err.path)}: {err.message}"
            for err in validator.iter_errors(raw_data)
        ]

        # 2. Rust core semantic validation
        json_str = json.dumps(raw_data)
        semantic_errors = _core.validate_policy(json_str)

        all_errors = schema_errors + semantic_errors
        if all_errors:
            raise PolicyValidationError(all_errors)

        return cls(raw=raw_data, json_str=json_str)

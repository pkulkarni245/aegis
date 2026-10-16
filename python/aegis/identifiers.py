"""Identifier verification and scrub checking per AEG-PII-004..007."""

from __future__ import annotations

import json
from typing import Any

import pyarrow as pa

from aegis import _core
from aegis.exceptions import ScrubVerificationError
from aegis.policy import Policy


def verify_identifiers(
    policy: Policy | dict[str, Any] | str,
    batch: pa.RecordBatch | pa.Table,
    enforce: bool = True,
) -> list[tuple[str, str, int]]:
    """Verify identifier columns against scrub rules and token formats.

    In ENFORCE mode (default), raises ScrubVerificationError if any check fails.
    In SHADOW mode (enforce=False), returns all failing (column, check, count) triples.
    """
    if isinstance(policy, Policy):
        policy_json = json.dumps(policy.raw)
    elif isinstance(policy, dict):
        policy_json = json.dumps(policy)
    else:
        policy_json = policy

    if isinstance(batch, pa.Table):
        batches = batch.to_batches()
        if not batches:
            return []
        all_failures: list[tuple[str, str, int]] = []
        for b in batches:
            b_failures: list[tuple[str, str, int]] = _core.verify_identifiers(
                policy_json, b, enforce=False
            )
            all_failures.extend(b_failures)
        if enforce and all_failures:
            raise ScrubVerificationError(all_failures)
        return all_failures

    failures: list[tuple[str, str, int]] = _core.verify_identifiers(
        policy_json, batch, enforce=False
    )
    if enforce and failures:
        raise ScrubVerificationError(failures)
    return failures

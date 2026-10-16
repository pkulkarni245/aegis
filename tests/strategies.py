"""Hypothesis strategies for differential and property testing of Aegis (Section 17.2).

Generates policies, class keys, batches and histories biased toward boundary conditions:
small classes near k, duplicates, nulls, novel values, and mixed types.
"""

from __future__ import annotations

from typing import Any

from hypothesis import strategies as st

QI_TYPES = ["integer", "string", "float", "date", "boolean"]
MODES = ["SHADOW", "ENFORCE"]
SUBJECT_MODELS = ["EVENT", "ENTITY"]


@st.composite
def quasi_identifier_strategy(draw: st.DrawFn, name: str) -> dict[str, Any]:
    """Generate a single quasi-identifier definition."""
    qi_type = draw(st.sampled_from(QI_TYPES))
    qi: dict[str, Any] = {"column": name, "type": qi_type}

    if qi_type == "string":
        norm_case = draw(st.sampled_from(["fold", "preserve"]))
        norm_collapse = draw(st.booleans())
        qi["normalize"] = {"case": norm_case, "collapse_whitespace": norm_collapse}
        if draw(st.booleans()):
            prefix_len = draw(st.integers(min_value=1, max_value=5))
            qi["generalize"] = {"prefix": prefix_len}
    elif qi_type in ("integer", "float"):
        if draw(st.booleans()):
            bin_w = draw(st.sampled_from([2.0, 5.0, 10.0]))
            origin = draw(st.sampled_from([0.0, 10.0]))
            qi["generalize"] = {"bin_width": bin_w, "origin": origin}

    return qi


@st.composite
def policy_dict_strategy(
    draw: st.DrawFn,
    *,
    min_d: int = 1,
    max_d: int = 4,
    subject_model: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Generate a valid Aegis policy dictionary."""
    num_qis = draw(st.integers(min_value=min_d, max_value=max_d))
    qis = [draw(quasi_identifier_strategy(f"q_{i}")) for i in range(num_qis)]
    qi_names = [qi["column"] for qi in qis]

    k = draw(st.integers(min_value=2, max_value=7))
    model = subject_model or draw(st.sampled_from(SUBJECT_MODELS))
    op_mode = mode or draw(st.sampled_from(MODES))

    anchors = draw(st.lists(st.sampled_from(qi_names), unique=True)) if qi_names else []

    policy: dict[str, Any] = {
        "policy_version": "1.0.0",
        "status": "approved",
        "table": {
            "adapter": "memory",
            "name": draw(st.sampled_from(["patients", "transactions", "encounters"])),
        },
        "integration_mode": "SDK",
        "mode": op_mode,
        "enforcement": {
            "approved_by": "compliance@example.com",
            "approved_at": "2026-10-16T10:00:00Z",
            "strict_enforcement": True,
        },
        "k": k,
        "subject_model": model,
        "quasi_identifiers": qis,
        "anchors": list(anchors),
        "identifiers": [],
        "operational_columns": ["batch_id"],
        "sensitive_columns": ["payload"],
        "transaction_mode": draw(st.sampled_from(["ROW_LEVEL_SPLIT", "ALL_OR_NOTHING"])),
        "all_or_nothing_action": draw(st.sampled_from(["QUARANTINE", "REJECT"])),
        "quarantine": {
            "mode": "AUGMENTED",
            "namespace": "quarantine",
            "retention_days": 90,
        },
        "stage1": {
            "enabled": False,
            "cliques": [],
        },
    }

    if model == "ENTITY":
        policy["entity_key"] = "subject_id"
        policy["identifiers"].append(
            {
                "column": "subject_id",
                "form": "KEYED_TOKEN",
                "subject": True,
            }
        )
    else:
        policy["event_attestation"] = {
            "attested_by": "auditor@example.com",
            "attested_at": "2026-10-16T10:00:00Z",
            "reason": "Independent observation rows",
        }

    return policy


@st.composite
def row_for_policy_strategy(
    draw: st.DrawFn,
    policy: dict[str, Any],
    *,
    pool: list[tuple[Any, ...]] | None = None,
    allow_null_anchor: bool = False,
) -> dict[str, Any]:
    """Generate a single row conforming to the policy, optionally sampled from a pool."""
    row: dict[str, Any] = {}
    qis = policy["quasi_identifiers"]
    anchors = set(policy.get("anchors", []))

    if pool and draw(st.booleans()):
        # Draw from existing class key pool
        chosen_tuple = draw(st.sampled_from(pool))
        for qi, val in zip(qis, chosen_tuple):
            row[qi["column"]] = val
    else:
        for qi in qis:
            col = qi["column"]
            qi_type = qi["type"]
            if qi_type == "integer":
                row[col] = draw(st.integers(min_value=1, max_value=100))
            elif qi_type == "float":
                row[col] = float(draw(st.integers(min_value=0, max_value=50)))
            elif qi_type == "string":
                row[col] = draw(st.sampled_from(["alpha", "beta", "gamma", "delta", "epsilon"]))
            elif qi_type == "boolean":
                row[col] = draw(st.booleans())
            elif qi_type == "date":
                row[col] = draw(st.sampled_from(["2026-01-01", "2026-06-15", "2026-10-16"]))

    # Occasionally inject null anchor to test MISSING_ANCHOR rule
    if allow_null_anchor and anchors and draw(st.sampled_from([True, False, False, False])):
        null_col = draw(st.sampled_from(list(anchors)))
        row[null_col] = None

    if policy.get("subject_model") == "ENTITY":
        row["subject_id"] = draw(st.sampled_from([f"pt_{i:04d}" for i in range(1, 20)]))

    row["batch_id"] = "b_001"
    row["payload"] = "sensitive_info"

    return row


@st.composite
def batch_strategy(
    draw: st.DrawFn,
    policy: dict[str, Any],
    *,
    min_size: int = 1,
    max_size: int = 25,
) -> list[dict[str, Any]]:
    """Generate a batch of rows with intentional class clustering around k."""
    size = draw(st.integers(min_value=min_size, max_value=max_size))
    # Create small pool of 2-5 distinct classes to encourage clustering
    pool_rows = [draw(row_for_policy_strategy(policy, allow_null_anchor=False)) for _ in range(4)]
    pool_tuples = []
    for pr in pool_rows:
        tup = tuple(pr[qi["column"]] for qi in policy["quasi_identifiers"])
        pool_tuples.append(tup)

    batch = [
        draw(row_for_policy_strategy(policy, pool=pool_tuples, allow_null_anchor=True))
        for _ in range(size)
    ]
    return batch

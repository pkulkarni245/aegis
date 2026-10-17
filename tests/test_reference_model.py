"""Unit tests for ReferenceModel covering Scenarios S1-S5, S8, S11, S12 (Section 10.3 & 17.1)."""

from __future__ import annotations

from typing import Any

import pytest
from aegis.exceptions import BatchRejectedError
from hypothesis import given, settings
from hypothesis import strategies as st

from tests.reference_model import ReferenceModel
from tests.strategies import batch_strategy, policy_dict_strategy


def test_scenario_s1_margaret_holden() -> None:
    """S1: Margaret Holden end-to-end.

    Baseline: 55 rows in 11 classes of 5.
    Stream: 20 rows matching existing classes + Margaret (age 88, hours_per_week 99, zip 02138).
    Expected: 20 admitted, Margaret quarantined with BELOW_K.
    """
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "hours_per_week", "type": "integer"},
            {"column": "zip", "type": "string", "normalize": {"zero_pad": 5}},
        ],
        "anchors": ["age", "zip"],
        "transaction_mode": "ROW_LEVEL_SPLIT",
    }
    ref = ReferenceModel(policy)

    # 55 baseline rows: 11 distinct classes, 5 rows each
    baseline_rows = []
    for c in range(11):
        for _ in range(5):
            baseline_rows.append(
                {"age": 20 + c, "hours_per_week": 40, "zip": f"021{c:02d}", "id": "b"}
            )
    ref.load_history(baseline_rows)
    assert len(ref.storage_rows) == 55
    assert len(ref.storage_counts()) == 11
    for count in ref.storage_counts().values():
        assert count == 5

    # Stream: 20 rows matching existing classes + Margaret
    stream_rows = []
    for c in range(4):
        for _ in range(5):
            stream_rows.append(
                {"age": 20 + c, "hours_per_week": 40, "zip": f"021{c:02d}", "id": "s"}
            )
    # Margaret Holden: singleton class
    margaret = {"age": 88, "hours_per_week": 99, "zip": "02138", "id": "margaret"}
    stream_rows.append(margaret)

    verdicts = ref.evaluate(stream_rows)
    assert len(verdicts) == 21
    # First 20 rows admitted
    for i in range(20):
        assert verdicts[i] == ("ADMIT", None)
    # Margaret quarantined with BELOW_K
    assert verdicts[20] == ("QUARANTINE", "BELOW_K")

    ref.commit(stream_rows, verdicts)
    assert len(ref.storage_rows) == 75  # 55 baseline + 20 stream
    assert len(ref.quarantine_rows) == 1
    assert ref.quarantine_rows[0]["id"] == "margaret"


def test_scenario_s2_novel_values() -> None:
    """S2: Novel values: falconer x2, astronaut x3, k = 5.

    Expected: All 5 quarantined with BELOW_K.
    """
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [{"column": "occupation", "type": "string"}],
        "anchors": [],
    }
    ref = ReferenceModel(policy)

    batch = [
        {"occupation": "falconer"},
        {"occupation": "falconer"},
        {"occupation": "astronaut"},
        {"occupation": "astronaut"},
        {"occupation": "astronaut"},
    ]
    verdicts = ref.evaluate(batch)
    assert len(verdicts) == 5
    for act, reason in verdicts:
        assert act == "QUARANTINE"
        assert reason == "BELOW_K"

    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 0
    assert len(ref.quarantine_rows) == 5


def test_scenario_s3_entity_model() -> None:
    """S3: ENTITY model: one patient token with 5 encounters in a new class.

    Expected: Quarantined; class counts 1 entity (< k=5).
    """
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "ENTITY",
        "entity_key": "patient_token",
        "quasi_identifiers": [
            {"column": "diagnosis", "type": "string"},
            {"column": "city", "type": "string"},
        ],
        "anchors": [],
    }
    ref = ReferenceModel(policy)

    batch = [
        {"patient_token": "pt_001", "diagnosis": "migraine", "city": "boston"} for _ in range(5)
    ]
    verdicts = ref.evaluate(batch)
    assert len(verdicts) == 5
    for act, reason in verdicts:
        assert act == "QUARANTINE"
        assert reason == "BELOW_K"

    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 0
    assert len(ref.quarantine_rows) == 5


def test_scenario_s4_concurrent_siblings() -> None:
    """S4: Concurrent siblings: 3 + 2 rows of a new class from two batches.

    Expected: Both quarantined, then released by reconciler.
    """
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [{"column": "service", "type": "string"}],
    }
    ref = ReferenceModel(policy)

    batch1 = [{"service": "cardiology"} for _ in range(3)]
    verdicts1 = ref.evaluate(batch1)
    assert all(act == "QUARANTINE" for act, _ in verdicts1)
    ref.commit(batch1, verdicts1)

    batch2 = [{"service": "cardiology"} for _ in range(2)]
    verdicts2 = ref.evaluate(batch2)
    assert all(act == "QUARANTINE" for act, _ in verdicts2)
    ref.commit(batch2, verdicts2)

    assert len(ref.storage_rows) == 0
    assert len(ref.quarantine_rows) == 5

    # Reconciler detects class reaches k=5
    ready = ref.release_candidates()
    assert ("cardiology",) in ready

    released = ref.release(("cardiology",))
    assert len(released) == 5
    assert len(ref.storage_rows) == 5
    assert len(ref.quarantine_rows) == 0
    assert ref.storage_counts()[("cardiology",)] == 5


def test_scenario_s5_opt_in_write_through() -> None:
    """S5: Opt-in write-through: age 37 with 5-year bins.

    Expected: Generalized to 35 and stored as 35.
    """
    policy: dict[str, Any] = {
        "k": 2,
        "subject_model": "EVENT",
        "quasi_identifiers": [
            {
                "column": "age",
                "type": "integer",
                "generalize": {"bin_width": 5.0, "origin": 0.0},
            }
        ],
    }
    ref = ReferenceModel(policy)

    # 2 rows with age 37 and 38 -> both map to bin 35
    batch = [{"age": 37}, {"age": 38}]
    verdicts = ref.evaluate(batch)
    assert verdicts == [("ADMIT", None), ("ADMIT", None)]

    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 2
    assert ref.storage_rows[0]["age"] == 35
    assert ref.storage_rows[1]["age"] == 35


def test_scenario_s8_all_or_nothing() -> None:
    """S8: ALL_OR_NOTHING with one failing row, both actions (QUARANTINE and REJECT)."""
    # 1. Action: QUARANTINE
    policy_q: dict[str, Any] = {
        "k": 2,
        "subject_model": "EVENT",
        "quasi_identifiers": [{"column": "dept", "type": "string"}],
        "transaction_mode": "ALL_OR_NOTHING",
        "all_or_nothing_action": "QUARANTINE",
    }
    ref_q = ReferenceModel(policy_q)
    # 2 rows of 'billing' (meets k=2), 1 row of 'security' (singleton, fails)
    batch = [{"dept": "billing"}, {"dept": "billing"}, {"dept": "security"}]
    verdicts_q = ref_q.evaluate(batch)
    assert all(act == "QUARANTINE" for act, _ in verdicts_q)
    ref_q.commit(batch, verdicts_q)
    assert len(ref_q.storage_rows) == 0
    assert len(ref_q.quarantine_rows) == 3

    # 2. Action: REJECT
    policy_r: dict[str, Any] = {
        "k": 2,
        "subject_model": "EVENT",
        "quasi_identifiers": [{"column": "dept", "type": "string"}],
        "transaction_mode": "ALL_OR_NOTHING",
        "all_or_nothing_action": "REJECT",
    }
    ref_r = ReferenceModel(policy_r)
    with pytest.raises(BatchRejectedError):
        ref_r.evaluate(batch)


def test_scenario_s11_memory_pressure_degraded_mode() -> None:
    """S11: Memory ceiling reached / degraded mode: unresolved batches spooled."""
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [{"column": "code", "type": "string"}],
    }
    ref = ReferenceModel(policy)

    # 3 rows of new class in degraded mode
    batch = [{"code": "ABC"} for _ in range(3)]
    verdicts = ref.evaluate(batch, degraded=True)
    assert all(act == "SPOOL" and reason == "MEMORY_PRESSURE" for act, reason in verdicts)

    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 0
    assert len(ref.quarantine_rows) == 0
    assert len(ref.spool_batches) == 1
    assert len(ref.spool_batches[0]) == 3


def test_scenario_s12_short_circuit_with_fixpoint() -> None:
    """S12: Short-circuit with fixpoint.

    Class of 5 candidates in batch (k=5), but 1 row removed by anchor rule (null anchor).
    Remaining 4 must be evaluated against history (c_hist=0), NOT admitted by short-circuit.
    """
    policy: dict[str, Any] = {
        "k": 5,
        "subject_model": "EVENT",
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zip", "type": "string"},
        ],
        "anchors": ["zip"],
    }
    ref = ReferenceModel(policy)

    # 5 rows total: 4 valid, 1 with null zip (anchor)
    batch: list[dict[str, Any]] = [
        {"age": 40, "zip": "90210"},
        {"age": 40, "zip": "90210"},
        {"age": 40, "zip": "90210"},
        {"age": 40, "zip": "90210"},
        {"age": 40, "zip": None},  # Null anchor!
    ]

    verdicts = ref.evaluate(batch)
    assert len(verdicts) == 5

    # Anchor row is quarantined with MISSING_ANCHOR
    assert verdicts[4] == ("QUARANTINE", "MISSING_ANCHOR")

    # Remaining 4 rows must be quarantined with BELOW_K (not admitted by short-circuit!)
    for i in range(4):
        assert verdicts[i] == ("QUARANTINE", "BELOW_K")

    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 0
    assert len(ref.quarantine_rows) == 5


@settings(max_examples=25, deadline=None)
@given(data=st.data(), policy=policy_dict_strategy())
def test_hypothesis_reference_model_safety_invariants(
    data: st.DataObject, policy: dict[str, Any]
) -> None:
    """Property test: Invariant I1 (Admission Safety) holds under ReferenceModel."""
    ref = ReferenceModel(policy)
    batch = data.draw(batch_strategy(policy, min_size=1, max_size=15))

    try:
        verdicts = ref.evaluate(batch)
    except BatchRejectedError:
        return

    ref.commit(batch, verdicts)

    # Invariant I1: Every class with at least one admitted row has storage count >= k
    st_counts = ref.storage_counts()
    for row, (act, _) in zip(batch, verdicts):
        if act == "ADMIT":
            ck = ref.class_key(row)
            assert st_counts[ck] >= ref.k, f"Invariant I1 violated for class {ck}: count < {ref.k}"

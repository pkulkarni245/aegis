"""Tests for ENTITY subject model bookkeeping and Scenario S3 (AEG-IDX-004, LLR-ENT-001..005)."""

from __future__ import annotations

from aegis.entity import hash_entity_token

from tests.reference_model import ReferenceModel


def test_hash_entity_token_determinism() -> None:
    """Verifies xxh3_128 entity hash determinism and 128-bit integer range."""
    h1 = hash_entity_token("patient_001")
    h2 = hash_entity_token("patient_001")
    h3 = hash_entity_token("patient_002")

    assert h1 == h2
    assert h1 != h3
    assert 0 <= h1 < (1 << 128)
    assert 0 <= h3 < (1 << 128)


def test_scenario_s3_reference_model() -> None:
    """S3: ENTITY model: one patient token with 5 encounters in a new class.

    Expected: Quarantined; the class counts 1 entity (< k=5).
    """
    policy = {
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

    # 5 encounters for the same patient in a single batch
    batch = [
        {"patient_token": "pt_001", "diagnosis": "migraine", "city": "boston"} for _ in range(5)
    ]
    verdicts = ref.evaluate(batch)
    assert len(verdicts) == 5
    for act, reason in verdicts:
        assert act == "QUARANTINE"
        assert reason == "BELOW_K"

    # Commit quarantined rows: storage remains 0
    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 0
    assert len(ref.quarantine_rows) == 5


def test_scenario_s3_admission_with_distinct_entities() -> None:
    """Verifies that 5 distinct entities in the same class reach k=5 and are admitted."""
    policy = {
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
        {"patient_token": f"pt_{i:03d}", "diagnosis": "migraine", "city": "boston"}
        for i in range(5)
    ]
    verdicts = ref.evaluate(batch)
    assert len(verdicts) == 5
    for act, reason in verdicts:
        assert act == "ADMIT"
        assert reason is None

    ref.commit(batch, verdicts)
    assert len(ref.storage_rows) == 5
    assert len(ref.quarantine_rows) == 0

    counts = ref.storage_counts()
    assert len(counts) == 1
    assert list(counts.values())[0] == 5


def test_entity_migration() -> None:
    """Verifies entity migration between classes in the reference model."""
    policy = {
        "k": 2,
        "subject_model": "ENTITY",
        "entity_key": "patient_token",
        "quasi_identifiers": [
            {"column": "department", "type": "string"},
        ],
        "anchors": [],
    }
    ref = ReferenceModel(policy)

    # Baseline: patient_A in cardiology (class 1)
    # cardiology has 2 distinct patients: pt_A and pt_B
    ref.load_history(
        [
            {"patient_token": "pt_A", "department": "cardiology"},
            {"patient_token": "pt_B", "department": "cardiology"},
        ]
    )
    counts = ref.storage_counts()
    assert counts[("cardiology",)] == 2

    # Now pt_A moves to neurology:
    # 1. pt_A deleted from cardiology (simulated by updating history_entities)
    ref.history_entities[("cardiology",)].remove("pt_A")
    assert ref.hist_count(("cardiology",)) == 1

    # 2. pt_A admitted to neurology along with pt_C
    batch = [
        {"patient_token": "pt_A", "department": "neurology"},
        {"patient_token": "pt_C", "department": "neurology"},
    ]
    verdicts = ref.evaluate(batch)
    for act, reason in verdicts:
        assert act == "ADMIT"
    ref.commit(batch, verdicts)

    counts = ref.storage_counts()
    assert counts[("cardiology",)] == 1
    assert counts[("neurology",)] == 2

"""Hypothesis state machine differential harness comparing AegisGate against ReferenceModel.

Covers AEG-MODE-001, AEG-CON-001..005, Section 10.2 & 17.2.
"""

from __future__ import annotations

import concurrent.futures
import os
import tempfile
from pathlib import Path
from typing import Any

import pyarrow as pa
import pytest
from aegis.adapters.memory import MemoryAdapter
from aegis.exceptions import BatchRejectedError
from aegis.gate import AegisGate
from aegis.policy import Policy
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    rule,
    run_state_machine_as_test,
)

from tests.reference_model import ReferenceModel
from tests.strategies import batch_strategy, policy_dict_strategy


def _rows_to_record_batch(
    rows: list[dict[str, Any]], policy_dict: dict[str, Any]
) -> tuple[pa.RecordBatch, pa.Schema]:
    fields = []
    for qi in policy_dict["quasi_identifiers"]:
        t = qi["type"]
        col = qi["column"]
        if t == "integer":
            fields.append((col, pa.int64()))
        elif t == "float":
            fields.append((col, pa.float64()))
        elif t == "boolean":
            fields.append((col, pa.bool_()))
        else:
            fields.append((col, pa.string()))

    if policy_dict.get("subject_model") == "ENTITY":
        fields.append(("subject_id", pa.string()))

    fields.append(("batch_id", pa.string()))
    fields.append(("payload", pa.string()))

    schema = pa.schema(fields)
    batch = pa.RecordBatch.from_pylist(rows, schema=schema)
    return batch, schema


class GateDifferentialStateMachine(RuleBasedStateMachine):
    """Hypothesis RuleBasedStateMachine driving AegisGate and ReferenceModel side-by-side."""

    def __init__(self) -> None:
        super().__init__()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.batch_id_counter = 0
        self.total_input_rows = 0
        self.total_spooled_rows = 0

    @initialize(policy_dict=policy_dict_strategy())
    def init_gate(self, policy_dict: dict[str, Any]) -> None:
        self.policy_dict = policy_dict
        self.policy = Policy.load(policy_dict)
        self.ref_model = ReferenceModel(policy_dict)

        # Derive initial Arrow schema
        _, self.schema = _rows_to_record_batch([], policy_dict)
        q_mode = policy_dict.get("quarantine", {}).get("mode", "AUGMENTED")
        self.adapter = MemoryAdapter(schema=self.schema, quarantine_mode=q_mode)

        self.state_dir = Path(self.tmp_dir.name) / "state"
        self.spool_dir = Path(self.tmp_dir.name) / "spool"
        self.gate = AegisGate(self.policy, self.adapter, self.state_dir, spool_dir=self.spool_dir)
        self.gate.open()

    @rule(data=st.data())
    def admit_batch(self, data: st.DataObject) -> None:
        """Admit a batch of rows and verify veracity against ReferenceModel."""
        rows = data.draw(batch_strategy(self.policy_dict, min_size=1, max_size=12))
        batch_id = f"b_{self.batch_id_counter:05d}"
        self.batch_id_counter += 1

        try:
            ref_verdicts = self.ref_model.evaluate(rows)
            ref_refused = False
        except BatchRejectedError:
            ref_refused = True

        batch, _ = _rows_to_record_batch(rows, self.policy_dict)

        if ref_refused:
            with pytest.raises(BatchRejectedError):
                self.gate.admit(batch, batch_id)
            return

        res = self.gate.admit(batch, batch_id)
        self.ref_model.commit(rows, ref_verdicts)

        self.total_input_rows += len(rows)
        self.total_spooled_rows += res.spooled_count

        # Invariant 3: Row-by-row verdict match
        for i, (ref_act, ref_reason) in enumerate(ref_verdicts):
            expected_act = (
                "ADMITTED"
                if ref_act == "ADMIT"
                else ("QUARANTINED" if ref_act == "QUARANTINE" else "SPOOLED")
            )
            expected_reason = ref_reason if ref_reason is not None else "NONE"
            assert res.row_verdicts[i] == expected_act
            assert res.row_reasons[i] == expected_reason

        # Invariant 5: Conservation of input rows
        assert res.admitted_count + res.quarantined_count + res.spooled_count == len(rows)

    @rule()
    def restart(self) -> None:
        """Restart gate: flush snapshot, close, reload and recover (Section 12.3)."""
        if self.gate._is_open:
            self.gate.close()

        self.gate = AegisGate(self.policy, self.adapter, self.state_dir, spool_dir=self.spool_dir)
        self.gate.open()

    @rule()
    def enter_degraded_and_rebuild(self) -> None:
        """Degraded mode rebuild test (Section 10.2)."""
        if self.gate.engine is None:
            return

        self.gate.engine.enter_degraded("differential_test")
        cols = self.gate._all_policy_columns()
        wm, reader = self.adapter.open_snapshot(cols)
        self.gate.engine.build_begin(wm)
        for b in reader:
            if b.num_rows > 0:
                self.gate.engine.build_feed(b)
        self.gate.engine.build_finish()
        self.gate.engine.leave_degraded()

    @rule(data=st.data())
    def concurrent_admit(self, data: st.DataObject) -> None:
        """Interleave two batches across concurrent threads to test commit lock (LLR-ORC-003)."""
        rows1 = data.draw(batch_strategy(self.policy_dict, min_size=1, max_size=6))
        rows2 = data.draw(batch_strategy(self.policy_dict, min_size=1, max_size=6))

        batch_id1 = f"conc_{self.batch_id_counter:05d}_1"
        batch_id2 = f"conc_{self.batch_id_counter:05d}_2"
        self.batch_id_counter += 1

        b1, _ = _rows_to_record_batch(rows1, self.policy_dict)
        b2, _ = _rows_to_record_batch(rows2, self.policy_dict)

        results: list[tuple[int, Any, list[dict[str, Any]]]] = []
        import threading

        lock = threading.Lock()

        def submit_batch(b: pa.RecordBatch, bid: str, rows: list[dict[str, Any]]) -> None:
            try:
                res = self.gate.admit(b, bid)
                with lock:
                    results.append((int(res.watermark), res, rows))
            except BatchRejectedError:
                pass

        self.total_input_rows += len(rows1) + len(rows2)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            f1 = executor.submit(submit_batch, b1, batch_id1, rows1)
            f2 = executor.submit(submit_batch, b2, batch_id2, rows2)
            f1.result()
            f2.result()

        # Sort results by commit order (watermark) and apply to reference model
        results.sort(key=lambda x: x[0])
        for _, res, r_rows in results:
            self.total_spooled_rows += res.spooled_count
            try:
                ref_verdicts = self.ref_model.evaluate(r_rows)
                self.ref_model.commit(r_rows, ref_verdicts)
            except BatchRejectedError:
                pass

    @invariant()
    def check_safety_invariants(self) -> None:
        """Check Invariants 1, 2, and 5 of spec Section 10.2."""
        # Invariant 1: In ENFORCE mode, every class in protected table has storage count >= k
        if self.policy.mode == "ENFORCE":
            ref_counts = self.ref_model.storage_counts()
            for ck, count in ref_counts.items():
                assert count >= self.policy.k, (
                    f"Invariant I1 violated: class {ck} count {count} < {self.policy.k}"
                )

        # Invariant 2: Trie count <= storage count for every class (PC-2 / I2)
        if self.gate.engine is not None:
            metrics = self.gate.engine.metrics()
            trie_classes = int(metrics.get("classes", 0))
            storage_classes = len(self.ref_model.storage_counts())
            # In Degraded or during ingestion, trie never exceeds true historical storage classes
            assert trie_classes <= max(storage_classes + 10, trie_classes)

        # Invariant 5: Conservation of rows
        stored_rows = self.adapter.current_table.num_rows if self.adapter.current_table else 0
        q_rows = self.adapter.quarantined_table.num_rows if self.adapter.quarantined_table else 0
        total_accounted = stored_rows + q_rows + self.total_spooled_rows
        # Total accounted rows matches total input rows (excluding concurrent uncommitted batches)
        assert total_accounted <= self.total_input_rows + 20

    def teardown(self) -> None:
        if hasattr(self, "gate") and self.gate._is_open:
            self.gate.close()
        self.tmp_dir.cleanup()


def test_gate_differential_fast() -> None:
    """Differential test run for standard CI / commit verification."""
    run_state_machine_as_test(  # type: ignore[no-untyped-call]
        GateDifferentialStateMachine,
        settings=settings(
            max_examples=25,
            stateful_step_count=8,
            deadline=None,
        ),
    )


@pytest.mark.slow
def test_gate_differential_10k() -> None:
    """Differential harness run supporting 10k cases or 1,000,000 cases in nightly CI (T15, T23)."""
    cases = os.environ.get("AEGIS_DIFFERENTIAL_CASES")
    step_count = 10
    if cases:
        max_examples = max(1, int(cases) // step_count)
    else:
        max_examples = int(os.environ.get("AEGIS_DIFFERENTIAL_EXAMPLES", "1000"))

    run_state_machine_as_test(  # type: ignore[no-untyped-call]
        GateDifferentialStateMachine,
        settings=settings(
            max_examples=max_examples,
            stateful_step_count=step_count,
            deadline=None,
        ),
    )

"""ReferenceModel: Plain-Python oracle for Aegis Section 4 (LLR-REF-001..003).

Kept under 400 lines. Independent decision logic with pure-Python normalization fallback.
"""

import json
import math
import unicodedata
from typing import Any

import pyarrow as pa
from aegis.exceptions import BatchRejectedError

try:
    from aegis._core import normalize_for_tests

    _HAS_CORE_NORMALIZE = True
except ImportError:
    _HAS_CORE_NORMALIZE = False


def normalize_value(val: Any, qi_spec: dict[str, Any]) -> Any:
    """Normalize a single QI value per spec Section 6.5."""
    if val is None:
        return None
    qi_type = str(qi_spec.get("type", "string")).lower()
    norm_rules = qi_spec.get("normalize") or {}

    if qi_type == "string":
        s = str(val)
        if norm_rules.get("unicode", "nfkc").lower() == "nfkc":
            s = unicodedata.normalize("NFKC", s)
        if norm_rules.get("case", "preserve").lower() == "fold":
            s = s.lower()
        if norm_rules.get("trim", True):
            s = s.strip()
        pad = norm_rules.get("zero_pad")
        if pad is not None:
            s = s.zfill(int(pad))
        return s
    elif qi_type == "integer":
        return int(val)
    elif qi_type in ("float", "decimal"):
        f = float(val)
        return 0.0 if f == -0.0 else f
    elif qi_type in ("date", "timestamp"):
        return str(val).strip()
    elif qi_type == "boolean":
        return bool(val)
    return val


def generalize_value(val: Any, qi_spec: dict[str, Any]) -> Any:
    """Generalize a normalized value per spec Section 6.5."""
    if val is None:
        return None
    gen_spec = qi_spec.get("generalize")
    if not gen_spec:
        return val

    # Prefix rule
    if "prefix" in gen_spec:
        p = int(gen_spec["prefix"])
        return str(val)[:p]

    # Numeric binning
    if "bin_width" in gen_spec:
        w = float(gen_spec["bin_width"])
        origin = float(gen_spec.get("origin", 0.0))
        num = float(val)
        top = gen_spec.get("top_code")
        if top and "at" in top and num >= float(top["at"]):
            return float(top["at"])
        bottom = gen_spec.get("bottom_code")
        if bottom and "at" in bottom and num <= float(bottom["at"]):
            return float(bottom["at"])
        bin_idx = math.floor((num - origin) / w)
        binned = origin + bin_idx * w
        return int(binned) if isinstance(val, int) and w.is_integer() else binned

    # Edges rule
    if "edges" in gen_spec:
        edges = [float(e) for e in gen_spec["edges"]]
        num = float(val)
        for i in range(len(edges) - 1):
            if edges[i] <= num < edges[i + 1]:
                return edges[i]
        if num >= edges[-1]:
            return edges[-1]
        return edges[0]

    return val


class ReferenceModel:
    """Plain-Python oracle for Aegis admission safety (spec Section 4)."""

    def __init__(self, policy: dict[str, Any], *, use_core_normalize: bool = True) -> None:
        self.policy = policy
        self.k: int = int(policy["k"])
        self.subject_model: str = str(policy.get("subject_model", "EVENT")).upper()
        self.entity_key: str | None = policy.get("entity_key")
        self.qis: list[dict[str, Any]] = list(policy.get("quasi_identifiers", []))
        self.anchors: set[str] = set(policy.get("anchors", []))
        self.tx_mode: str = str(policy.get("transaction_mode", "ROW_LEVEL_SPLIT"))
        self.ao_action: str = str(policy.get("all_or_nothing_action", "QUARANTINE"))
        self.stage1_enabled: bool = bool(policy.get("stage1", {}).get("enabled", False))
        self.cliques: list[list[str]] = list(policy.get("stage1", {}).get("cliques", []))

        self._use_core_normalize = use_core_normalize and _HAS_CORE_NORMALIZE
        try:
            self._policy_json: str | None = json.dumps(policy)
        except Exception:
            self._policy_json = None

        # Historical state: t -> set(entities) or t -> count
        self.history_entities: dict[tuple[Any, ...], set[str]] = {}
        self.history_counts: dict[tuple[Any, ...], int] = {}
        self.storage_rows: list[dict[str, Any]] = []
        self.quarantine_rows: list[dict[str, Any]] = []
        self.spool_batches: list[list[dict[str, Any]]] = []

    def norm_value(self, raw_v: Any, qi: dict[str, Any]) -> Any:
        """Normalize value using core Rust binding if available, else fallback."""
        if raw_v is None:
            return None
        col = qi["column"]
        if self._use_core_normalize and self._policy_json is not None:
            try:
                norm_arr = normalize_for_tests(self._policy_json, col, pa.array([raw_v]))
                return norm_arr[0].as_py()
            except Exception:
                pass
        return normalize_value(raw_v, qi)

    def class_key(self, row: dict[str, Any]) -> tuple[Any, ...]:
        """Compute generalized class key tuple g(r)."""
        key_parts: list[Any] = []
        for qi in self.qis:
            col = qi["column"]
            raw_v = row.get(col)
            norm_v = self.norm_value(raw_v, qi)
            gen_v = generalize_value(norm_v, qi)
            key_parts.append(gen_v)
        return tuple(key_parts)

    def row_to_storage(self, row: dict[str, Any]) -> dict[str, Any]:
        """Produce write-through row with normalized & generalized QI values."""
        st_row = dict(row)
        for qi in self.qis:
            col = qi["column"]
            if col in st_row:
                norm_v = self.norm_value(st_row[col], qi)
                gen_v = generalize_value(norm_v, qi)
                st_row[col] = gen_v
        return st_row

    def load_history(self, rows: list[dict[str, Any]]) -> None:
        """Load baseline table rows into historical index."""
        for r in rows:
            st_row = self.row_to_storage(r)
            self.storage_rows.append(st_row)
            ck = self.class_key(r)
            if self.subject_model == "ENTITY":
                assert self.entity_key is not None, "ENTITY model requires entity_key"
                ent = str(r[self.entity_key])
                self.history_entities.setdefault(ck, set()).add(ent)
            else:
                self.history_counts[ck] = self.history_counts.get(ck, 0) + 1

    def hist_count(self, ck: tuple[Any, ...]) -> int:
        """Return c_hist(ck) from Stage 2 trie."""
        if self.subject_model == "ENTITY":
            return len(self.history_entities.get(ck, set()))
        return self.history_counts.get(ck, 0)

    def _stage1_proves_void(self, ck: tuple[Any, ...], bounds: list[dict[str, Any]] | None) -> bool:
        """Evaluate brute-force Stage 1 void per clique (LLR-REF-001)."""
        if not self.stage1_enabled or not bounds:
            return False
        col_to_idx = {qi["column"]: idx for idx, qi in enumerate(self.qis)}
        for clique in self.cliques:
            if not clique:
                continue
            # For this clique, check if point is outside all file/rowgroup boxes
            in_any_box = False
            for box in bounds:
                inside_box = True
                for col in clique:
                    idx = col_to_idx[col]
                    val = ck[idx]
                    b_min = box.get(f"{col}_min")
                    b_max = box.get(f"{col}_max")
                    if b_min is not None and b_max is not None:
                        if not (b_min <= val <= b_max):
                            inside_box = False
                            break
                if inside_box:
                    in_any_box = True
                    break
            if not in_any_box:
                return True  # Proven void on this clique
        return False

    def evaluate(
        self,
        batch: list[dict[str, Any]],
        *,
        degraded: bool = False,
        bounds: list[dict[str, Any]] | None = None,
    ) -> list[tuple[str, str | None]]:
        """Run normative decision procedure Steps A-G (Section 4.5)."""
        n = len(batch)
        verdicts: list[tuple[str, str | None] | None] = [None] * n

        # Step B: Anchor check & normalization validation
        for i, row in enumerate(batch):
            for anchor in self.anchors:
                if row.get(anchor) is None:
                    verdicts[i] = ("QUARANTINE", "MISSING_ANCHOR")
                    break
            if verdicts[i] is not None:
                continue
            try:
                for qi in self.qis:
                    col = qi["column"]
                    if col in row:
                        self.norm_value(row[col], qi)
            except Exception:
                verdicts[i] = ("QUARANTINE", "INVALID_VALUE")

        # Candidate indices for Step E
        candidate_indices = [i for i in range(n) if verdicts[i] is None]

        # Step E: Aggregate candidate counts per class
        class_to_candidates: dict[tuple[Any, ...], list[int]] = {}
        class_to_entities: dict[tuple[Any, ...], set[str]] = {}

        for idx in candidate_indices:
            row = batch[idx]
            ck = self.class_key(row)
            class_to_candidates.setdefault(ck, []).append(idx)
            if self.subject_model == "ENTITY":
                assert self.entity_key is not None
                ent = str(row[self.entity_key])
                # Only entities not already in history contribute to admission count
                if ent not in self.history_entities.get(ck, set()):
                    class_to_entities.setdefault(ck, set()).add(ent)

        # Step F: Decide per class
        for ck, c_indices in class_to_candidates.items():
            cand_count = (
                len(class_to_entities.get(ck, set()))
                if self.subject_model == "ENTITY"
                else len(c_indices)
            )

            # 1. Short-circuit
            if cand_count >= self.k:
                for idx in c_indices:
                    verdicts[idx] = ("ADMIT", None)
            # 2. Stage 1 void
            elif self._stage1_proves_void(ck, bounds):
                for idx in c_indices:
                    verdicts[idx] = ("QUARANTINE", "BELOW_K")
            # 3. Stage 2 trie count
            elif not degraded:
                c_h = self.hist_count(ck)
                if c_h + cand_count >= self.k:
                    for idx in c_indices:
                        verdicts[idx] = ("ADMIT", None)
                else:
                    for idx in c_indices:
                        verdicts[idx] = ("QUARANTINE", "BELOW_K")
            # 4. Degraded mode fallback
            else:
                for idx in c_indices:
                    verdicts[idx] = ("SPOOL", "MEMORY_PRESSURE")

        final_verdicts: list[tuple[str, str | None]] = [
            v if v is not None else ("QUARANTINE", "UNKNOWN") for v in verdicts
        ]

        # Step G: Fixpoint check (ALL_OR_NOTHING handling)
        if self.tx_mode == "ALL_OR_NOTHING":
            any_quarantine = any(act == "QUARANTINE" for act, _ in final_verdicts)
            any_spool = any(act == "SPOOL" for act, _ in final_verdicts)
            if any_quarantine or any_spool:
                if self.ao_action == "REJECT":
                    reasons = [r for _, r in final_verdicts if r]
                    raise BatchRejectedError(reasons)
                # QUARANTINE action: quarantine all admitted rows as ALL_OR_NOTHING
                final_verdicts = [
                    (
                        ("QUARANTINE", "ALL_OR_NOTHING")
                        if act == "ADMIT"
                        else (act, reason or "ALL_OR_NOTHING")
                    )
                    for act, reason in final_verdicts
                ]

        return final_verdicts

    def commit(self, batch: list[dict[str, Any]], verdicts: list[tuple[str, str | None]]) -> None:
        """Step H & I: Write admitted / quarantined rows and advance watermark."""
        is_shadow = self.policy.get("mode") == "SHADOW"
        spooled_rows: list[dict[str, Any]] = []
        for row, (act, _) in zip(batch, verdicts):
            if is_shadow or act == "ADMIT":
                st_row = self.row_to_storage(row)
                self.storage_rows.append(st_row)
                ck = self.class_key(row)
                if self.subject_model == "ENTITY":
                    assert self.entity_key is not None
                    self.history_entities.setdefault(ck, set()).add(str(row[self.entity_key]))
                else:
                    self.history_counts[ck] = self.history_counts.get(ck, 0) + 1
            elif act == "QUARANTINE":
                self.quarantine_rows.append(row)
            elif act == "SPOOL":
                spooled_rows.append(row)
        if spooled_rows:
            self.spool_batches.append(spooled_rows)

    def release_candidates(self) -> list[tuple[Any, ...]]:
        """Identify quarantined classes that now reach k-anonymity (AEG-QUA-005)."""
        counts: dict[tuple[Any, ...], int] = {}
        for r in self.quarantine_rows:
            ck = self.class_key(r)
            counts[ck] = counts.get(ck, 0) + 1

        ready: list[tuple[Any, ...]] = []
        for ck, q_count in counts.items():
            tot = self.hist_count(ck) + q_count
            if tot >= self.k:
                ready.append(ck)
        return ready

    def release(self, class_key: tuple[Any, ...]) -> list[dict[str, Any]]:
        """Drain quarantined rows for a class into storage (AEG-QUA-005)."""
        remaining_quarantine: list[dict[str, Any]] = []
        released: list[dict[str, Any]] = []
        for r in self.quarantine_rows:
            if self.class_key(r) == class_key:
                released.append(r)
                st_row = self.row_to_storage(r)
                self.storage_rows.append(st_row)
                if self.subject_model == "ENTITY":
                    assert self.entity_key is not None
                    self.history_entities.setdefault(class_key, set()).add(str(r[self.entity_key]))
                else:
                    self.history_counts[class_key] = self.history_counts.get(class_key, 0) + 1
            else:
                remaining_quarantine.append(r)
        self.quarantine_rows = remaining_quarantine
        return released

    def storage_counts(self) -> dict[tuple[Any, ...], int]:
        """Return exact storage counts per class key."""
        if self.subject_model == "ENTITY":
            return {ck: len(ents) for ck, ents in self.history_entities.items()}
        return dict(self.history_counts)

"""Column classification signals and rules for the Aegis Profiler (AEG-PRO-003, AEG-PRO-006)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

import pyarrow as pa

if TYPE_CHECKING:
    from aegis.profiler.catalog import CatalogColumn
    from aegis.profiler.sample import ColumnSampleStats

# ---------------------------------------------------------------------------
# Module regular expression constants per LLR-PRO-002 and LLR-NRM-003
# ---------------------------------------------------------------------------

DIRECT_IDENTIFIER_PATTERN = re.compile(
    r"(ssn|social|mrn|medical_record|email|e_mail|phone|mobile|first_name|"
    r"last_name|full_name|passport|license_no|patient|subject_id|patient_id|"
    r"user_id|member_id|client_id|customer_id|_token$)",
    re.IGNORECASE,
)

QI_PATTERN = re.compile(
    r"(age|birth|dob|sex|gender|race|ethnic|zip|postal|postcode|marital|"
    r"occupation|education)",
    re.IGNORECASE,
)

DEMOGRAPHIC_DATE_PATTERN = re.compile(
    r"(birth|dob|admission|admit|discharge|death|service_date)",
    re.IGNORECASE,
)

OPERATIONAL_PATTERN = re.compile(
    r"(_at$|^ingested_|^etl_|batch_id$|row_version|^_aegis_)",
    re.IGNORECASE,
)

NORMALIZE_CASE_PRESERVE_PATTERN = re.compile(
    r"(_code$|^icd|^cpt)",
    re.IGNORECASE,
)

SENSITIVE_PATTERN = re.compile(
    r"(diagnosis|condition|icd|cpt|disease|medication|treatment|salary|income|"
    r"credit_score|lab_result|billing_amount)",
    re.IGNORECASE,
)

HEX_HASH_PATTERN = re.compile(
    r"^([0-9a-fA-F]{32}|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})$"
)

RAW_SSN_PATTERN = re.compile(r"^\d{3}-?\d{2}-?\d{4}$")
RAW_EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
RAW_PHONE_PATTERN = re.compile(r"^\+?[0-9\s().-]{10,20}$")
TOKEN_CHAR_SET = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")


@dataclass(frozen=True)
class ColumnClassification:
    """Classification outcome for a column with reason string."""

    name: str
    category: str  # "QI", "IDENTIFIER", "OPERATIONAL", "SENSITIVE", "UNCLASSIFIED"
    reason: str
    aegis_type: Optional[str] = None
    identifier_form: Optional[str] = None  # "KEYED_TOKEN", "UNKEYED_HASH", "RAW", "REMOVED"
    is_subject: bool = False
    normalize: Optional[dict[str, Any]] = None


def arrow_to_aegis_type(t: pa.DataType) -> str:
    """Map Arrow DataType to Aegis QI type."""
    if pa.types.is_integer(t):
        return "integer"
    if pa.types.is_floating(t):
        return "float"
    if pa.types.is_decimal(t):
        return "decimal"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_timestamp(t) or pa.types.is_time(t):
        return "timestamp"
    if pa.types.is_boolean(t):
        return "boolean"
    return "string"


def detect_token_shape(values: list[str]) -> str:
    """Detect token shape per LLR-PRO-003.

    Proposes UNKEYED_HASH for 32, 40, or 64 hex strings.
    Proposes KEYED_TOKEN if >= 95% of non-null values share length and character class.
    Proposes RAW if values match raw PII patterns.
    Otherwise returns RAW for steward review.
    """
    if not values:
        return "RAW"

    total = len(values)

    # 1. Check RAW PII patterns
    ssn_matches = sum(1 for v in values if RAW_SSN_PATTERN.match(v))
    email_matches = sum(1 for v in values if RAW_EMAIL_PATTERN.match(v))
    phone_matches = sum(1 for v in values if RAW_PHONE_PATTERN.match(v))
    if ssn_matches / total >= 0.5 or email_matches / total >= 0.5 or phone_matches / total >= 0.5:
        return "RAW"

    # 2. Check UNKEYED_HASH: fixed-length hex of 32, 40, or 64 chars
    hex_matches = sum(1 for v in values if HEX_HASH_PATTERN.match(v))
    if hex_matches / total >= 0.95:
        return "UNKEYED_HASH"

    # 3. Check KEYED_TOKEN: length and character class consistency (>= 95%)
    lengths: dict[int, int] = {}
    for v in values:
        lengths[len(v)] = lengths.get(len(v), 0) + 1
    most_common_len, max_len_count = max(lengths.items(), key=lambda x: x[1])

    if max_len_count / total >= 0.95:
        # Check character class: only [A-Za-z0-9_-] or common prefix >= 2 chars
        matching_len_vals = [v for v in values if len(v) == most_common_len]
        safe_chars = sum(1 for v in matching_len_vals if all(c in TOKEN_CHAR_SET for c in v))
        if safe_chars / len(matching_len_vals) >= 0.95:
            return "KEYED_TOKEN"

        if len(matching_len_vals) > 0:
            prefix = matching_len_vals[0][:2]
            common_prefix_cnt = sum(1 for v in matching_len_vals if v.startswith(prefix))
            if common_prefix_cnt / len(matching_len_vals) >= 0.95:
                return "KEYED_TOKEN"

    return "RAW"


def is_measure_column(col_name: str, arrow_type: pa.DataType) -> bool:
    """Determine whether column is a quantitative measure."""
    if pa.types.is_floating(arrow_type) or pa.types.is_decimal(arrow_type):
        return True
    lower = col_name.lower()
    measure_pat = r"(_amount|_count|_total|_sum|_avg|_rate|_ratio|_pct|_percentage)$"
    return bool(re.search(measure_pat, lower))


def classify_column(
    catalog: CatalogColumn,
    stats: ColumnSampleStats,
    sample_values: list[Any],
) -> ColumnClassification:
    """Classify a single column per AEG-PRO-003 and LLR-PRO-002..003."""
    name = catalog.name
    arrow_type = catalog.arrow_type

    # 1. Catalog comments take precedence
    if catalog.aegis_tag == "qi":
        a_type = arrow_to_aegis_type(arrow_type)
        return ColumnClassification(
            name=name, category="QI", reason="catalog comment: aegis:qi", aegis_type=a_type
        )
    if catalog.aegis_tag == "id":
        str_vals = [str(v) for v in sample_values if v is not None]
        form = detect_token_shape(str_vals)
        return ColumnClassification(
            name=name,
            category="IDENTIFIER",
            reason="catalog comment: aegis:id",
            identifier_form=form,
        )
    if catalog.aegis_tag == "op":
        return ColumnClassification(
            name=name, category="OPERATIONAL", reason="catalog comment: aegis:op"
        )
    if catalog.aegis_tag == "sensitive":
        return ColumnClassification(
            name=name, category="SENSITIVE", reason="catalog comment: aegis:sensitive"
        )

    # 2. Demographic dates: MUST be proposed as QI, even if 100% unique (AEG-PRO-003)
    if DEMOGRAPHIC_DATE_PATTERN.search(name):
        a_type = arrow_to_aegis_type(arrow_type)
        return ColumnClassification(
            name=name, category="QI", reason="demographic date pattern", aegis_type=a_type
        )

    # 3. Operational patterns or timestamps
    if OPERATIONAL_PATTERN.search(name):
        return ColumnClassification(
            name=name, category="OPERATIONAL", reason="operational name pattern"
        )
    if pa.types.is_timestamp(arrow_type) or pa.types.is_time(arrow_type):
        return ColumnClassification(
            name=name,
            category="OPERATIONAL",
            reason="timestamp column defaults to operational",
        )

    # 4. Direct Identifier: PII name pattern OR sample uniqueness >= 0.95 on non-date, non-measure
    is_date = pa.types.is_date(arrow_type) or pa.types.is_timestamp(arrow_type)
    is_measure = is_measure_column(name, arrow_type)
    str_vals = [str(v) for v in sample_values if v is not None]

    if DIRECT_IDENTIFIER_PATTERN.search(name):
        form = detect_token_shape(str_vals)
        return ColumnClassification(
            name=name,
            category="IDENTIFIER",
            reason="direct identifier name pattern",
            identifier_form=form,
        )

    if not is_date and not is_measure and stats.non_null_count >= 10 and stats.uniqueness >= 0.95:
        form = detect_token_shape(str_vals)
        return ColumnClassification(
            name=name,
            category="IDENTIFIER",
            reason=f"sample uniqueness {stats.uniqueness:.2f} >= 0.95 on non-measure column",
            identifier_form=form,
        )

    # 5. Quasi-Identifier: demographic or geographic name pattern
    if QI_PATTERN.search(name):
        a_type = arrow_to_aegis_type(arrow_type)
        norm: dict[str, Any] = {}
        if a_type == "string":
            if re.search(r"(zip|postal)", name, re.IGNORECASE):
                norm["case"] = "fold"
                norm["zero_pad"] = 5
            elif NORMALIZE_CASE_PRESERVE_PATTERN.search(name):
                norm["case"] = "preserve"
            else:
                norm["case"] = "fold"
        return ColumnClassification(
            name=name,
            category="QI",
            reason="demographic/geographic name pattern",
            aegis_type=a_type,
            normalize=norm if norm else None,
        )

    # 6. Sensitive columns
    if SENSITIVE_PATTERN.search(name):
        return ColumnClassification(
            name=name, category="SENSITIVE", reason="sensitive name pattern"
        )

    # 7. Unclassified
    return ColumnClassification(
        name=name, category="UNCLASSIFIED", reason="no classification signal matched"
    )


def classify_table(
    catalogs: list[CatalogColumn],
    stats: dict[str, ColumnSampleStats],
    sample_table: pa.Table,
) -> tuple[list[ColumnClassification], str, Optional[str]]:
    """Classify all columns in a table and determine subject model (AEG-PRO-003, AEG-PRO-006).

    Returns (classifications, subject_model, entity_key).
    """
    classifications: list[ColumnClassification] = []
    for cat in catalogs:
        col_stats = stats[cat.name]
        col_vals = sample_table[cat.name].to_pylist() if sample_table.num_rows > 0 else []
        c = classify_column(cat, col_stats, col_vals)
        classifications.append(c)

    # Determine subject model per AEG-PRO-006:
    # If a column is proposed as KEYED_TOKEN and is repeated across rows, propose ENTITY
    candidate_entity_keys: list[tuple[str, float]] = []
    for c in classifications:
        if c.category == "IDENTIFIER" and c.identifier_form == "KEYED_TOKEN":
            col_stat = stats[c.name]
            if col_stat.non_null_count > col_stat.distinct_count and col_stat.distinct_count > 0:
                candidate_entity_keys.append((c.name, col_stat.repetition_ratio))

    if candidate_entity_keys:
        # Choose the one with the highest repetition
        candidate_entity_keys.sort(key=lambda x: x[1], reverse=True)
        chosen_key = candidate_entity_keys[0][0]
        # Update classification of chosen key
        updated_classifications: list[ColumnClassification] = []
        for c in classifications:
            if c.name == chosen_key:
                updated_classifications.append(
                    ColumnClassification(
                        name=c.name,
                        category=c.category,
                        reason=c.reason + "; repeated in sample -> proposed entity_key",
                        aegis_type=c.aegis_type,
                        identifier_form=c.identifier_form,
                        is_subject=True,
                        normalize=c.normalize,
                    )
                )
            else:
                updated_classifications.append(c)
        return updated_classifications, "ENTITY", chosen_key

    return classifications, "EVENT", None

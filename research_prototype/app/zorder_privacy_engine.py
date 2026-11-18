"""
Generic Z-order privacy gating engine for lakehouse transactions.
Maps arbitrary quasi-identifier tuples to space-filling Morton curves,
enforcing k-anonymity bounds at commit time without full table scans.
"""

import math
import hashlib
from dataclasses import dataclass, field
from typing import Dict, List, Tuple, Any, Optional, Union
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq


def bit_interleave_2d(x: int, y: int, bits: int = 32) -> int:
    # fast 2d bit interleaving
    z = 0
    for i in range(bits):
        z |= ((x & (1 << i)) << i) | ((y & (1 << i)) << (i + 1))
    return z


def bit_interleave_nd(coords: List[int], bits_per_dim: int = 16) -> int:
    # generic n-dimensional morton space-filling curve
    d = len(coords)
    z = 0
    for bit_idx in range(bits_per_dim):
        for dim_idx in range(d):
            bit_val = (coords[dim_idx] >> bit_idx) & 1
            z |= (bit_val << (bit_idx * d + dim_idx))
    return z


class GenericDomainEncoder:
    """
    Normalizes arbitrary data types (ints, floats, strings, dates)
    into uniform discrete integers in [0, 2^B - 1].
    """
    def __init__(self, bits_per_dim: int = 16):
        self.bits = bits_per_dim
        self.max_val = (1 << bits_per_dim) - 1
        self.column_stats: Dict[str, Dict[str, Any]] = {}

    def fit_column(self, col_name: str, values: Union[List[Any], np.ndarray, pa.Array]):
        if isinstance(values, pa.Array):
            values = values.to_pylist()
        elif isinstance(values, np.ndarray):
            values = values.tolist()

        clean_vals = [v for v in values if v is not None]
        has_null = len(clean_vals) < len(values)
        if not clean_vals:
            if col_name not in self.column_stats:
                self.column_stats[col_name] = {"type": "empty", "min": 0, "max": 1, "has_null": has_null}
            return

        sample = clean_vals[0]
        if isinstance(sample, (int, np.integer, float, np.floating)):
            min_v = float(min(clean_vals))
            max_v = float(max(clean_vals))
            is_int = all(isinstance(v, (int, np.integer)) or (isinstance(v, float) and v.is_integer()) for v in clean_vals[:500])
            if col_name in self.column_stats and self.column_stats[col_name].get("type") == "numeric":
                cur = self.column_stats[col_name]
                cur["min"] = min(cur["min"], min_v)
                cur["max"] = max(cur["max"], max_v, cur["min"] + 1e-6)
                cur["has_null"] = cur.get("has_null", False) or has_null
                cur["is_int"] = cur.get("is_int", False) and is_int
            else:
                self.column_stats[col_name] = {
                    "type": "numeric",
                    "min": min_v,
                    "max": max(max_v, min_v + 1e-6),
                    "is_int": is_int,
                    "has_null": has_null
                }
        else:
            # categorical or string: build or expand mapping
            unique_vals = sorted(list(set(str(v) for v in clean_vals)))
            if col_name in self.column_stats and self.column_stats[col_name].get("type") == "categorical":
                cur = self.column_stats[col_name]
                val_map = cur.get("val_map", {})
                for v in unique_vals:
                    if v not in val_map:
                        val_map[v] = len(val_map)
                cur["cardinality"] = max(len(val_map), 1)
                cur["has_null"] = cur.get("has_null", False) or has_null
            else:
                val_map = {v: idx for idx, v in enumerate(unique_vals)}
                self.column_stats[col_name] = {
                    "type": "categorical",
                    "val_map": val_map,
                    "cardinality": max(len(unique_vals), 1),
                    "has_null": has_null
                }

    def encode_value(self, col_name: str, val: Any) -> int:
        stats = self.column_stats.get(col_name)
        if not stats or stats["type"] == "empty":
            return 0

        # None/null: dedicated sentinel coordinate distinct from underflow
        # Sentinel = max_val (top of in-domain range), reserved exclusively for nulls
        if val is None:
            return self.max_val

        if stats["type"] == "numeric":
            try:
                num_v = float(val)
            except (ValueError, TypeError):
                return self.max_val  # unparseable -> treat as null sentinel
            
            span = stats["max"] - stats["min"]
            if span <= 0:
                span = 1.0

            # coordinate 0: underflow void
            if num_v < stats["min"]:
                return 0
            # coordinate max_val-1: overflow void (clamped, not unbounded)
            # clamped to max_val-1 to prevent bit-interleave overflow aliasing
            if num_v > stats["max"]:
                return self.max_val - 1

            # in-domain mapped to [1, max_val - 3] to avoid sentinel/void coords
            usable_range = max(self.max_val - 4, 1)
            # exact lossless integer bijection when domain span fits in usable_range
            if stats.get("is_int") and span <= usable_range:
                return 1 + int(round(num_v - stats["min"]))
            
            norm = (num_v - stats["min"]) / span
            norm = max(0.0, min(1.0, norm))
            return 1 + int(norm * usable_range)

        # categorical encoding: in-domain mapped to [1, max_val - 3]
        str_v = str(val)
        val_map = stats.get("val_map", {})
        if str_v in val_map:
            rank = val_map[str_v]
            card = max(stats.get("cardinality", 1), 1)
            usable_range = max(self.max_val - 4, 1)
            # exact lossless bijection when cardinality fits in usable_range
            if card <= usable_range:
                return 1 + rank
            norm = rank / card
            return 1 + int(norm * usable_range)

        # novel unseen categorical: map to overflow void (clamped)
        return self.max_val - 1

    def is_out_of_domain(self, row: Dict[str, Any], qi_columns: List[str]) -> bool:
        # returns True if any QI is strictly outside historical domain bounds
        for col in qi_columns:
            val = row.get(col)
            stats = self.column_stats.get(col)
            if not stats:
                continue
            if val is None:
                # If column historically never contained nulls, incoming null is out of domain
                if not stats.get("has_null", False):
                    return True
                continue
            if stats["type"] == "numeric":
                try:
                    num_v = float(val)
                    if num_v < stats["min"] or num_v > stats["max"]:
                        return True
                except (ValueError, TypeError):
                    return True
            elif stats["type"] == "categorical":
                str_v = str(val)
                val_map = stats.get("val_map", {})
                if str_v not in val_map:
                    return True
        return False

    def encode_row(self, row: Dict[str, Any], qi_columns: List[str]) -> int:
        coords = [self.encode_value(col, row.get(col)) for col in qi_columns]
        return bit_interleave_nd(coords, self.bits)


@dataclass
class PrivacyZBound:
    file_uri: str
    z_min: int
    z_max: int
    record_count: int
    is_safe: bool = False
    metadata: Dict[str, Any] = field(default_factory=dict)

    def contains(self, z: int) -> bool:
        return self.z_min <= z <= self.z_max


@dataclass
class ZBoundManifest:
    snapshot_id: int
    k_threshold: int
    safe_intervals: List[PrivacyZBound] = field(default_factory=list)
    unsafe_intervals: List[PrivacyZBound] = field(default_factory=list)

    def add_interval(self, bound: PrivacyZBound):
        target = self.safe_intervals if bound.is_safe else self.unsafe_intervals
        target.append(bound)
        self.sort_and_compact()

    def sort_and_compact(self):
        # sort safe intervals by z_min and compact contiguous/overlapping intervals
        if not self.safe_intervals:
            return
        self.safe_intervals.sort(key=lambda b: (b.z_min, b.z_max))
        merged: List[PrivacyZBound] = []
        cur = self.safe_intervals[0]

        for nxt in self.safe_intervals[1:]:
            # merge if contiguous or overlapping
            if nxt.z_min <= cur.z_max + 1:
                cur = PrivacyZBound(
                    file_uri=f"{cur.file_uri};{nxt.file_uri}",
                    z_min=cur.z_min,
                    z_max=max(cur.z_max, nxt.z_max),
                    record_count=cur.record_count + nxt.record_count,
                    is_safe=True
                )
            else:
                merged.append(cur)
                cur = nxt
        merged.append(cur)
        self.safe_intervals = merged
        self.unsafe_intervals.sort(key=lambda b: (b.z_min, b.z_max))

    def classify_coordinate(self, z: int) -> Tuple[str, Optional[PrivacyZBound]]:
        # binary search in sorted safe intervals: O(log M)
        low, high = 0, len(self.safe_intervals) - 1
        while low <= high:
            mid = (low + high) // 2
            cand = self.safe_intervals[mid]
            if cand.z_min <= z <= cand.z_max:
                return "SAFE_ZONE", cand
            elif z < cand.z_min:
                high = mid - 1
            else:
                low = mid + 1

        # check unsafe intervals
        for cand in self.unsafe_intervals:
            if cand.z_min <= z <= cand.z_max:
                return "UNSAFE_ZONE", cand

        # fell in between all intervals: deterministic void gap
        return "VOID_GAP", None


@dataclass
class GatingEvaluationResult:
    is_compliant: bool
    status: str
    total_candidate_records: int
    num_unique_classes: int
    self_sufficient_classes: int
    safe_zone_matches: int
    void_gap_breaches: int
    micro_scanned_classes: int
    micro_scanned_files: List[str]
    latency_ms: float
    violations: List[Dict[str, Any]] = field(default_factory=list)


class ZOrderPrivacyEngine:
    """
    Main evaluation engine. Intercepts candidate commits and
    decides admission based on ZBoundManifest.
    """
    def __init__(self, qi_columns: List[str], k_threshold: int = 5, bits_per_dim: int = 16):
        self.qi_columns = qi_columns
        self.k = k_threshold
        self.encoder = GenericDomainEncoder(bits_per_dim=bits_per_dim)
        self.manifest = ZBoundManifest(snapshot_id=0, k_threshold=k_threshold)

    def fit_schema(self, table: Union[pa.Table, List[Dict[str, Any]]]):
        if isinstance(table, pa.Table):
            for col in self.qi_columns:
                if col in table.column_names:
                    self.encoder.fit_column(col, table[col])
        elif isinstance(table, list) and table:
            for col in self.qi_columns:
                vals = [r.get(col) for r in table]
                self.encoder.fit_column(col, vals)

    def register_file(self, file_uri: str, table: pa.Table, is_safe_override: Optional[bool] = None) -> PrivacyZBound:
        # compute z-bounds for a parquet file and register in manifest
        total_rows = len(table) if isinstance(table, (pa.Table, list)) else 0
        if total_rows == 0:
            bound = PrivacyZBound(file_uri, 0, 0, 0, is_safe=False)
            self.manifest.add_interval(bound)
            return bound

        if isinstance(table, pa.Table):
            # Fast columnar aggregation in native C++
            agg = table.group_by(self.qi_columns).aggregate([(self.qi_columns[0], "count")])
            col_data = [agg[c].to_pylist() for c in self.qi_columns]
            counts = agg[len(self.qi_columns)].to_pylist()
            z_min = float('inf')
            z_max = float('-inf')
            for i in range(len(agg)):
                row_dict = {c: col_data[d][i] for d, c in enumerate(self.qi_columns)}
                z = self.encoder.encode_row(row_dict, self.qi_columns)
                if z < z_min:
                    z_min = z
                if z > z_max:
                    z_max = z
            is_safe = is_safe_override if is_safe_override is not None else all(c >= self.k for c in counts)
        else:
            rows = table
            z_values = [self.encoder.encode_row(r, self.qi_columns) for r in rows]
            z_min = min(z_values)
            z_max = max(z_values)
            if is_safe_override is not None:
                is_safe = is_safe_override
            else:
                from collections import Counter
                qi_tuples = [tuple(r.get(c) for c in self.qi_columns) for r in rows]
                counts = Counter(qi_tuples)
                is_safe = all(cnt >= self.k for cnt in counts.values())

        bound = PrivacyZBound(
            file_uri=file_uri,
            z_min=int(z_min),
            z_max=int(z_max),
            record_count=total_rows,
            is_safe=is_safe
        )
        self.manifest.add_interval(bound)
        return bound

    def evaluate_candidate_batch(
        self,
        candidate_records: Union[pa.Table, List[Dict[str, Any]]],
        allow_micro_scans: bool = True
    ) -> GatingEvaluationResult:
        import time
        t_start = time.perf_counter()

        if isinstance(candidate_records, pa.Table):
            rows = candidate_records.to_pylist()
        else:
            rows = candidate_records

        total_records = len(rows)
        if total_records == 0:
            return GatingEvaluationResult(
                is_compliant=True,
                status="EMPTY_BATCH",
                total_candidate_records=0,
                num_unique_classes=0,
                self_sufficient_classes=0,
                safe_zone_matches=0,
                void_gap_breaches=0,
                micro_scanned_classes=0,
                micro_scanned_files=[],
                latency_ms=0.0
            )

        # compute local batch equivalence classes
        class_records: Dict[Tuple, List[Dict[str, Any]]] = {}
        for r in rows:
            qi_key = tuple(r.get(c) for c in self.qi_columns)
            if qi_key not in class_records:
                class_records[qi_key] = []
            class_records[qi_key].append(r)

        self_sufficient = 0
        safe_matches = 0
        void_breaches = 0
        micro_scans = 0
        scanned_files = set()
        violations = []

        # evaluate each unique class
        for qi_key, recs in class_records.items():
            c_new = len(recs)
            # tier 1: local batch meets k by itself
            if c_new >= self.k:
                self_sufficient += 1
                continue

            sample_row = recs[0]
            # out of domain check: guaranteed void gap (c_hist = 0)
            if self.encoder.is_out_of_domain(sample_row, self.qi_columns):
                void_breaches += 1
                violations.append({
                    "qi_tuple": dict(zip(self.qi_columns, qi_key)),
                    "z_coord": None,
                    "c_new": c_new,
                    "reason": "OUT_OF_DOMAIN_OUTLIER"
                })
                continue

            # tier 2: evaluate z coordinate against manifest
            z_coord = self.encoder.encode_row(sample_row, self.qi_columns)
            zone, matched_bound = self.manifest.classify_coordinate(z_coord)

            if zone == "SAFE_ZONE":
                # matches established safe cluster
                safe_matches += 1
                continue

            if zone == "VOID_GAP":
                # deterministic outlier: novel singleton in empty space
                void_breaches += 1
                violations.append({
                    "qi_tuple": dict(zip(self.qi_columns, qi_key)),
                    "z_coord": z_coord,
                    "c_new": c_new,
                    "reason": "VOID_GAP_SINGLETON_OUTLIER"
                })
                continue

            if zone == "UNSAFE_ZONE":
                # boundary ambiguity: check if we can micro-scan the single file
                if not allow_micro_scans or not matched_bound:
                    void_breaches += 1
                    violations.append({
                        "qi_tuple": dict(zip(self.qi_columns, qi_key)),
                        "z_coord": z_coord,
                        "c_new": c_new,
                        "reason": "UNSAFE_BOUNDARY_REJECTED"
                    })
                    continue

                scanned_files.add(matched_bound.file_uri)
                c_hist = self._micro_scan_parquet_file(matched_bound.file_uri, qi_key)
                micro_scans += 1
                if c_hist + c_new >= self.k:
                    # threshold reached: safely admitted
                    safe_matches += 1
                else:
                    void_breaches += 1
                    violations.append({
                        "qi_tuple": dict(zip(self.qi_columns, qi_key)),
                        "z_coord": z_coord,
                        "c_new": c_new,
                        "c_hist": c_hist,
                        "reason": "BOUNDARY_INSUFFICIENT_DENSITY"
                    })

        t_elapsed = (time.perf_counter() - t_start) * 1000.0
        is_compliant = (void_breaches == 0)

        return GatingEvaluationResult(
            is_compliant=is_compliant,
            status="COMPLIANT" if is_compliant else "PRIVACY_DRIFT_DETECTED",
            total_candidate_records=total_records,
            num_unique_classes=len(class_records),
            self_sufficient_classes=self_sufficient,
            safe_zone_matches=safe_matches,
            void_gap_breaches=void_breaches,
            micro_scanned_classes=micro_scans,
            micro_scanned_files=list(scanned_files),
            latency_ms=round(t_elapsed, 3),
            violations=violations
        )

    def _micro_scan_parquet_file(self, file_uri: str, target_qi_key: Tuple) -> int:
        # scan single file dictionary or columns without scanning table
        try:
            pq_file = pq.ParquetFile(file_uri)
            # read only the quasi-identifier columns
            table = pq_file.read(columns=self.qi_columns)
            rows = table.to_pylist()
            count = 0
            for r in rows:
                key = tuple(r.get(c) for c in self.qi_columns)
                if key == target_qi_key:
                    count += 1
            return count
        except Exception:
            return 0

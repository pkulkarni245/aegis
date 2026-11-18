"""
drift_algorithm.py
==================
Core mathematical primitive for O(1) N-dimensional k-anonymity privacy drift estimation.
Treats manifest column bounds as Minimum Bounding Rectangles (MBRs), combines
1D range spans and Apache DataSketches Theta sketch NDVs, and computes the MaxEnt
Equivalence Class Density (k_est) to prevent privacy degradation without data scans.
"""

import math
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass, field


@dataclass
class ColumnBounds:
    """Represents the 1D bounds and statistics for a single quasi-identifier column."""
    column_id: int
    column_name: str
    lower_bound: float
    upper_bound: float
    ndv: Optional[float] = None  # Number of Distinct Values (e.g. from Theta sketch)
    null_count: int = 0
    value_count: int = 0

    @property
    def range_span(self) -> float:
        """1D Range R = max(upper - lower + 1, 1.0) for discrete/continuous bounds."""
        if self.upper_bound < self.lower_bound:
            return 1.0
        # For discrete integers, span is upper - lower + 1
        return max(float(self.upper_bound - self.lower_bound + 1.0), 1.0)

    @property
    def effective_ndv(self) -> float:
        """Effective distinct values: uses Theta sketch NDV if present, bounded by range span."""
        if self.ndv is not None and self.ndv > 0:
            return min(self.ndv, self.range_span)
        # Default to range span or 1.0 if unknown
        return max(self.range_span, 1.0)


@dataclass
class DriftEvaluationResult:
    """Result of the MaxEnt Mondrian Privacy Drift estimation."""
    is_compliant: bool
    k_threshold: float
    k_estimated: float
    total_records: int
    dimension_count: int
    mbr_volume: float
    joint_cardinality: float
    quasi_identifiers: List[str]
    column_details: Dict[str, Dict[str, Any]]
    violation_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_compliant": self.is_compliant,
            "k_threshold": self.k_threshold,
            "k_estimated": round(self.k_estimated, 4),
            "total_records": self.total_records,
            "dimension_count": self.dimension_count,
            "mbr_volume": round(self.mbr_volume, 4),
            "joint_cardinality": round(self.joint_cardinality, 4),
            "quasi_identifiers": self.quasi_identifiers,
            "column_details": self.column_details,
            "violation_reason": self.violation_reason,
        }


class MaxEntMondrianEstimator:
    """
    MaxEnt Mondrian Privacy Drift Estimator.
    
    Mathematical Formulation:
    -------------------------
    Given N incoming records and d quasi-identifier dimensions Q = {q_1, q_2, ..., q_d}:
    1. For each q_i, extract MBR bounds [L_i, U_i] and NDV_i (Theta sketch).
    2. Compute 1D Range Span: R_i = max(U_i - L_i + 1, 1.0).
    3. The N-dimensional MBR bounding volume is V = Prod_{i=1}^d R_i.
    4. Under Maximum Entropy (MaxEnt) without cross-column correlation priors,
       the active joint discrete cell capacity is D_joint = Prod_{i=1}^d NDV_i.
       Bounded by hyper-volume: M = min(V, D_joint).
    5. The Expected Equivalence Class Density (k_est) across active cells is:
       k_est = N / M = N / Prod_{i=1}^d NDV_i.
       
    Decision Rule:
    --------------
    If k_est >= k_threshold (default k=5): PASS (High k-anonymity preserved)
    If k_est < k_threshold: REJECT with HTTP 400 (Privacy Drift Violation)
    """

    def __init__(self, k_threshold: float = 5.0):
        self.k_threshold = float(k_threshold)

    def estimate_density(
        self,
        record_count: int,
        columns: List[ColumnBounds]
    ) -> DriftEvaluationResult:
        """
        Estimate k-anonymity density for a batch of records and quasi-identifier bounds.
        
        Complexity: O(d) where d is the number of quasi-identifiers.
        Because d << 20 in practice, this executes in O(1) constant time,
        bypassing multi-gigabyte/terabyte data scans entirely!
        """
        if not columns or record_count <= 0:
            return DriftEvaluationResult(
                is_compliant=False,
                k_threshold=self.k_threshold,
                k_estimated=0.0,
                total_records=record_count,
                dimension_count=len(columns),
                mbr_volume=0.0,
                joint_cardinality=0.0,
                quasi_identifiers=[c.column_name for c in columns],
                column_details={},
                violation_reason="Zero records or no quasi-identifier columns specified."
            )

        mbr_volume = 1.0
        joint_cardinality = 1.0
        column_details: Dict[str, Dict[str, Any]] = {}
        qi_names: List[str] = []

        for col in columns:
            qi_names.append(col.column_name)
            r_i = col.range_span
            ndv_i = col.effective_ndv

            mbr_volume *= r_i
            joint_cardinality *= ndv_i

            column_details[col.column_name] = {
                "column_id": col.column_id,
                "lower_bound": col.lower_bound,
                "upper_bound": col.upper_bound,
                "range_span": r_i,
                "ndv": ndv_i,
                "null_count": col.null_count,
            }

        # Effective discrete domain size M = min(mbr_volume, joint_cardinality)
        effective_domain_size = max(min(mbr_volume, joint_cardinality), 1.0)

        # Expected density per equivalence class: k_est = N / effective_domain_size
        k_est = float(record_count) / effective_domain_size

        is_compliant = k_est >= self.k_threshold
        violation_reason = None

        if not is_compliant:
            violation_reason = (
                f"Privacy Drift Violation: Estimated k-anonymity drops below threshold. "
                f"(Estimated k={k_est:.4f}, Required k={self.k_threshold:.1f}, "
                f"Records={record_count}, Joint NDV Space={effective_domain_size:.1f})"
            )

        return DriftEvaluationResult(
            is_compliant=is_compliant,
            k_threshold=self.k_threshold,
            k_estimated=k_est,
            total_records=record_count,
            dimension_count=len(columns),
            mbr_volume=mbr_volume,
            joint_cardinality=joint_cardinality,
            quasi_identifiers=qi_names,
            column_details=column_details,
            violation_reason=violation_reason,
        )

    def evaluate_manifest_entries(
        self,
        total_record_count: int,
        aggregated_bounds: Dict[str, Tuple[float, float, int]],  # name -> (min, max, col_id)
        column_ndvs: Optional[Dict[str, float]] = None,
    ) -> DriftEvaluationResult:
        """
        Convenience evaluator for aggregated manifest entries.
        
        :param total_record_count: Total added records across manifest data files.
        :param aggregated_bounds: Dict of column_name -> (global_lower, global_upper, column_id)
        :param column_ndvs: Optional Theta sketch NDVs per column name.
        """
        if column_ndvs is None:
            column_ndvs = {}

        columns: List[ColumnBounds] = []
        for col_name, (lower, upper, col_id) in aggregated_bounds.items():
            ndv = column_ndvs.get(col_name)
            columns.append(
                ColumnBounds(
                    column_id=col_id,
                    column_name=col_name,
                    lower_bound=lower,
                    upper_bound=upper,
                    ndv=ndv
                )
            )

        return self.estimate_density(total_record_count, columns)

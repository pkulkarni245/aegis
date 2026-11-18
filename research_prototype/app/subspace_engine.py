import time
from typing import List, Dict, Any, Union, Tuple
import pyarrow as pa
from app.zorder_privacy_engine import ZOrderPrivacyEngine, GatingEvaluationResult

class SubspaceZOrderEngine:
    """
    Orchestrates multiple Z-Order engines across different sub-space projections (cliques).
    Mitigates the curse of dimensionality by enforcing tight bounds in dense lower-dimensional slices.
    """
    def __init__(self, cliques: List[List[str]], k_threshold: int = 5, bits_per_dim: int = 16):
        self.cliques = cliques
        self.k = k_threshold
        # initialize a dedicated engine for each subspace
        self.sub_engines = [
            ZOrderPrivacyEngine(qi_columns=clique, k_threshold=k_threshold, bits_per_dim=bits_per_dim)
            for clique in cliques
        ]
        
        # tracking metrics
        self.total_records_processed = 0

    def fit_schema(self, table: Union[pa.Table, List[Dict[str, Any]]]):
        """ Fits encoding statistics for all subspace engines """
        for engine in self.sub_engines:
            engine.fit_schema(table)

    def register_file(self, file_uri: str, table: pa.Table, is_safe_override: bool = None):
        """ Registers file bounds in every subspace projection """
        for engine in self.sub_engines:
            engine.register_file(file_uri, table, is_safe_override)

    def evaluate_candidate_batch(
        self,
        candidate_records: Union[pa.Table, List[Dict[str, Any]]],
        allow_micro_scans: bool = True
    ) -> GatingEvaluationResult:
        """
        Evaluates a batch against all subspace cliques. 
        A record is strictly safe if and only if it is safe across ALL projections.
        If ANY projection flags it as a void gap or unsafe, it is intercepted.
        """
        t_start = time.perf_counter()
        
        if isinstance(candidate_records, pa.Table):
            rows = candidate_records.to_pylist()
        else:
            rows = candidate_records
            
        total_records = len(rows)
        if total_records == 0:
            return self._empty_result()
            
        self.total_records_processed += total_records
        
        # to properly optimize, we first group records globally, but since subspaces 
        # project down, we can evaluate each row against each engine.
        # for human-like realism and performance, we'll evaluate engines sequentially.
        # if a row fails early in engine A, we don't even need to check engine B.
        
        void_breaches = 0
        micro_scans = 0
        scanned_files = set()
        safe_matches = 0
        violations = []
        
        # compute global equivalence classes for local batch density
        # stable, deterministic ordering (preserves clique declaration order)
        global_qi = list(dict.fromkeys(col for clique in self.cliques for col in clique))
        class_records: Dict[Tuple, List[Dict[str, Any]]] = {}
        for r in rows:
            qi_key = tuple(r.get(c) for c in global_qi)
            if qi_key not in class_records:
                class_records[qi_key] = []
            class_records[qi_key].append(r)
            
        self_sufficient = 0
        
        for qi_key, recs in class_records.items():
            c_new = len(recs)
            if c_new >= self.k:
                self_sufficient += 1
                safe_matches += c_new
                continue
                
            sample_row = recs[0]
            is_globally_safe = True
            
            for engine in self.sub_engines:
                # project to this subspace
                sub_key = tuple(sample_row.get(c) for c in engine.qi_columns)
                
                if engine.encoder.is_out_of_domain(sample_row, engine.qi_columns):
                    void_breaches += c_new
                    violations.append({
                        "qi_tuple": dict(zip(engine.qi_columns, sub_key)),
                        "reason": f"OUT_OF_DOMAIN_IN_SUBSPACE_{engine.qi_columns}"
                    })
                    is_globally_safe = False
                    break
                    
                z_coord = engine.encoder.encode_row(sample_row, engine.qi_columns)
                zone, matched_bound = engine.manifest.classify_coordinate(z_coord)
                
                if zone == "VOID_GAP":
                    void_breaches += c_new
                    violations.append({
                        "qi_tuple": dict(zip(engine.qi_columns, sub_key)),
                        "reason": f"VOID_GAP_IN_SUBSPACE_{engine.qi_columns}"
                    })
                    is_globally_safe = False
                    break
                    
                elif zone == "UNSAFE_ZONE":
                    if not allow_micro_scans or not matched_bound:
                        void_breaches += c_new
                        violations.append({
                            "qi_tuple": dict(zip(engine.qi_columns, sub_key)),
                            "reason": f"UNSAFE_BOUNDARY_REJECTED_{engine.qi_columns}"
                        })
                        is_globally_safe = False
                        break
                        
                    # trigger micro scan
                    scanned_files.add(matched_bound.file_uri)
                    c_hist = engine._micro_scan_parquet_file(matched_bound.file_uri, sub_key)
                    micro_scans += 1
                    
                    if c_hist + c_new < self.k:
                        void_breaches += c_new
                        violations.append({
                            "qi_tuple": dict(zip(engine.qi_columns, sub_key)),
                            "c_hist": c_hist,
                            "reason": f"INSUFFICIENT_DENSITY_{engine.qi_columns}"
                        })
                        is_globally_safe = False
                        break
                        
            if is_globally_safe:
                safe_matches += c_new
                
        t_elapsed = (time.perf_counter() - t_start) * 1000.0
        
        return GatingEvaluationResult(
            is_compliant=(void_breaches == 0),
            status="COMPLIANT" if void_breaches == 0 else "PRIVACY_DRIFT_DETECTED",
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
        
    def _empty_result(self):
        return GatingEvaluationResult(
            is_compliant=True, status="EMPTY_BATCH", total_candidate_records=0,
            num_unique_classes=0, self_sufficient_classes=0, safe_zone_matches=0,
            void_gap_breaches=0, micro_scanned_classes=0, micro_scanned_files=[],
            latency_ms=0.0, violations=[]
        )

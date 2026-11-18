import time
from typing import List, Dict, Any, Union, Tuple
import pyarrow as pa
from app.zorder_privacy_engine import GatingEvaluationResult, GenericDomainEncoder
from app.subspace_engine import SubspaceZOrderEngine
from app.prefix_trie import DeterministicPrefixTrie

class HybridSpatialTrieEngine:
    """
    The ultimate zero-I/O, zero-slip privacy drift gate.
    Phase 1: Subspace Z-Order Engine (Spatial gating, fast numerical outlier rejection).
    Phase 2: Deterministic Prefix Trie (Algebraic gating, perfect Cartesian verification).
    """
    def __init__(self, cliques: List[List[str]], global_qi: List[str], k_threshold: int = 5, bits_per_dim: int = 16):
        self.cliques = cliques
        self.global_qi = global_qi
        self.k = k_threshold
        # Dedicated global encoder across all quasi-identifiers
        self.global_encoder = GenericDomainEncoder(bits_per_dim=bits_per_dim)
        # Spatial Gate
        self.spatial_gate = SubspaceZOrderEngine(cliques=cliques, k_threshold=k_threshold, bits_per_dim=bits_per_dim)
        # Algebraic Gate
        self.algebraic_gate = DeterministicPrefixTrie()
        
    def fit_schema(self, table: Union[pa.Table, List[Dict[str, Any]]]):
        self.spatial_gate.fit_schema(table)
        if isinstance(table, pa.Table):
            for col in self.global_qi:
                if col in table.column_names:
                    self.global_encoder.fit_column(col, table[col])
        elif isinstance(table, list) and table:
            for col in self.global_qi:
                vals = [r.get(col) for r in table]
                self.global_encoder.fit_column(col, vals)

    def generate_manifest(self, table: pa.Table, file_uri: str):
        """
        Background job to build both spatial bounds and the algebraic trie.
        No live stream is blocked during this phase.
        """
        # 1. Build Subspace bounds
        self.spatial_gate.register_file(file_uri, table)
        
        # 2. Build Algebraic Trie (extract exact k-compliant equivalence classes)
        if isinstance(table, pa.Table):
            agg = table.group_by(self.global_qi).aggregate([(self.global_qi[0], "count")])
            col_data = [agg[c].to_pylist() for c in self.global_qi]
            counts = agg[len(self.global_qi)].to_pylist()
            for i in range(len(agg)):
                enc_tup = tuple(self.global_encoder.encode_value(self.global_qi[d], col_data[d][i]) for d in range(len(self.global_qi)))
                self.algebraic_gate.insert(enc_tup, count=counts[i])
        else:
            from collections import Counter
            encoded_tuples = []
            for r in table:
                encoded_val = tuple(self.global_encoder.encode_value(col, r.get(col)) for col in self.global_qi)
                encoded_tuples.append(encoded_val)
            counts = Counter(encoded_tuples)
            for enc_tup, count in counts.items():
                self.algebraic_gate.insert(enc_tup, count=count)

    def evaluate_candidate_batch(self, candidate_records: Union[pa.Table, List[Dict[str, Any]]]) -> GatingEvaluationResult:
        """
        Evaluates a candidate batch against the historical trie.
        Pure read-only evaluation: does NOT modify the trie.
        Call commit_batch() separately after a successful evaluation
        if you want to accumulate the admitted records for future audits.
        """
        t_start = time.perf_counter()
        
        if isinstance(candidate_records, pa.Table):
            total_records = len(candidate_records)
            if total_records == 0:
                return self.spatial_gate._empty_result()
            agg = candidate_records.group_by(self.global_qi).aggregate([(self.global_qi[0], "count")])
            col_data = [agg[c].to_pylist() for c in self.global_qi]
            counts = agg[len(self.global_qi)].to_pylist()
            class_items = [
                (tuple(col_data[d][i] for d in range(len(self.global_qi))), counts[i])
                for i in range(len(agg))
            ]
        else:
            total_records = len(candidate_records)
            if total_records == 0:
                return self.spatial_gate._empty_result()
            from collections import Counter
            qi_tuples = [tuple(r.get(c) for c in self.global_qi) for r in candidate_records]
            class_counts = Counter(qi_tuples)
            class_items = list(class_counts.items())
            
        safe_matches = 0
        spatial_rejections = 0
        algebraic_rejections = 0
        violations = []
        d_len = len(self.global_qi)
        g_stats = [self.global_encoder.column_stats.get(c) for c in self.global_qi]
        sub_engines = self.spatial_gate.sub_engines

        for qi_key, c_new in class_items:
            # Phase 0: Self-sufficient batch short-circuit (Invariant I1: c_new >= k is safe)
            if c_new >= self.k:
                safe_matches += c_new
                continue

            # Phase 1: Spatial Gate (domain-bounds & subspace void pre-filter)
            is_out_of_domain = False
            for d in range(d_len):
                st = g_stats[d]
                if not st:
                    continue
                v = qi_key[d]
                if v is None:
                    if not st.get("has_null", False):
                        is_out_of_domain = True
                        break
                    continue
                if st["type"] == "numeric":
                    try:
                        nv = float(v)
                        if nv < st["min"] or nv > st["max"]:
                            is_out_of_domain = True
                            break
                    except (ValueError, TypeError):
                        is_out_of_domain = True
                        break
                elif st["type"] == "categorical":
                    if str(v) not in st.get("val_map", {}):
                        is_out_of_domain = True
                        break
                    
            if is_out_of_domain:
                spatial_rejections += c_new
                if len(violations) < 100:
                    violations.append({
                        "qi_tuple": dict(zip(self.global_qi, qi_key)),
                        "c_new": c_new,
                        "reason": "SPATIAL_GATE_REJECTION_OUT_OF_DOMAIN"
                    })
                continue

            # Phase 1.1: Query Subspace Z-Order engines for spatial void gaps
            is_spatial_void = False
            row_dict = dict(zip(self.global_qi, qi_key))
            for engine in sub_engines:
                if engine.manifest.safe_intervals or engine.manifest.unsafe_intervals:
                    z = engine.encoder.encode_row(row_dict, engine.qi_columns)
                    status, _ = engine.manifest.classify_coordinate(z)
                    if status == "VOID_GAP":
                        is_spatial_void = True
                        break

            if is_spatial_void:
                spatial_rejections += c_new
                if len(violations) < 100:
                    violations.append({
                        "qi_tuple": row_dict,
                        "c_new": c_new,
                        "reason": "SPATIAL_GATE_REJECTION_SUBSPACE_VOID"
                    })
                continue
                
            # Phase 2: Algebraic Gate (exact frequency verification)
            encoded_tup = tuple(self.global_encoder.encode_value(self.global_qi[d], qi_key[d]) for d in range(d_len))
            c_hist = self.algebraic_gate.get_frequency(encoded_tup)
            
            if c_hist + c_new < self.k:
                algebraic_rejections += c_new
                if len(violations) < 100:
                    violations.append({
                        "qi_tuple": dict(zip(self.global_qi, qi_key)),
                        "c_hist": c_hist,
                        "c_new": c_new,
                        "c_total": c_hist + c_new,
                        "reason": "ALGEBRAIC_GATE_INSUFFICIENT_FREQUENCY" if c_hist > 0 else "ALGEBRAIC_GATE_REJECTION_NOVEL_COMBINATION"
                    })
                continue
                
            safe_matches += c_new

        t_elapsed = (time.perf_counter() - t_start) * 1000.0
        void_breaches = spatial_rejections + algebraic_rejections
        
        return GatingEvaluationResult(
            is_compliant=(void_breaches == 0),
            status="COMPLIANT" if void_breaches == 0 else "PRIVACY_DRIFT_DETECTED",
            total_candidate_records=total_records,
            num_unique_classes=len(class_items),
            self_sufficient_classes=0,
            safe_zone_matches=safe_matches,
            void_gap_breaches=void_breaches,
            micro_scanned_classes=0,
            micro_scanned_files=[],
            latency_ms=round(t_elapsed, 3),
            violations=violations
        )

    def commit_batch(self, candidate_records: Union[pa.Table, List[Dict[str, Any]]]):
        """
        Explicitly accumulates a batch of records into the trie.
        Call this AFTER a successful evaluate_candidate_batch to make
        the admitted records visible to future audits.
        """
        if isinstance(candidate_records, pa.Table):
            agg = candidate_records.group_by(self.global_qi).aggregate([(self.global_qi[0], "count")])
            col_data = [agg[c].to_pylist() for c in self.global_qi]
            counts = agg[len(self.global_qi)].to_pylist()
            for i in range(len(agg)):
                enc_tup = tuple(self.global_encoder.encode_value(self.global_qi[d], col_data[d][i]) for d in range(len(self.global_qi)))
                self.algebraic_gate.insert(enc_tup, count=counts[i])
        else:
            from collections import Counter
            encoded = []
            for r in candidate_records:
                enc = tuple(self.global_encoder.encode_value(col, r.get(col)) for col in self.global_qi)
                encoded.append(enc)
            counts = Counter(encoded)
            for enc_tup, count in counts.items():
                self.algebraic_gate.insert(enc_tup, count=count)

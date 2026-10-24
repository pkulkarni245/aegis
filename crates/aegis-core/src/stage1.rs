//! Stage 1: Spatial Void Gate (AEG-SPA-001..010, LLR-S1-001..042).
//!
//! Provides order-preserving quantization, Morton encoding (up to 3 dimensions, 48 bits),
//! interval tree indexing with augmented prefix-max arrays, and exact box refinement.

use arrow_array::cast::AsArray;
use arrow_array::{Array, RecordBatch};
use hashbrown::HashMap;
use serde::{Deserialize, Serialize};

use crate::error::CoreError;
use crate::generalize::generalize_value;
use crate::ingest::ingest_array_column;
use crate::normalize::normalize_value;
use crate::policy::Policy;
use crate::trie::Watermark;
use crate::value::{OrderingKey, Value};

/// 1D Morton encode: 16-bit code to u64.
#[inline]
pub fn morton_encode_1d(x0: u16) -> u64 {
    x0 as u64
}

/// 2D Morton encode: interleaves bits of two 16-bit codes into a 32-bit Morton code (LLR-S1-020).
#[inline]
pub fn morton_encode_2d(x0: u16, x1: u16) -> u64 {
    let mut z: u64 = 0;
    for j in 0..16 {
        let b0 = ((x0 as u64 >> j) & 1) << (2 * j);
        let b1 = ((x1 as u64 >> j) & 1) << (2 * j + 1);
        z |= b0 | b1;
    }
    z
}

/// 3D Morton encode: interleaves bits of three 16-bit codes into a 48-bit Morton code (LLR-S1-020).
#[inline]
pub fn morton_encode_3d(x0: u16, x1: u16, x2: u16) -> u64 {
    let mut z: u64 = 0;
    for j in 0..16 {
        let b0 = ((x0 as u64 >> j) & 1) << (3 * j);
        let b1 = ((x1 as u64 >> j) & 1) << (3 * j + 1);
        let b2 = ((x2 as u64 >> j) & 1) << (3 * j + 2);
        z |= b0 | b1 | b2;
    }
    z
}

/// Morton encodes 1, 2, or 3 coordinate codes (LLR-S1-020).
#[inline]
pub fn morton_encode(coords: &[u16]) -> u64 {
    match coords.len() {
        1 => morton_encode_1d(coords[0]),
        2 => morton_encode_2d(coords[0], coords[1]),
        3 => morton_encode_3d(coords[0], coords[1], coords[2]),
        _ => panic!("Clique dimensions must be 1, 2, or 3"),
    }
}

/// De-interleaves a Morton code back into coordinates (LLR-S1-022).
pub fn morton_decode(z: u64, dims: usize) -> Vec<u16> {
    assert!((1..=3).contains(&dims), "Dimensions must be 1..=3");
    let mut coords = vec![0u16; dims];
    for j in 0..16 {
        for (i, coord) in coords.iter_mut().enumerate() {
            let bit = (z >> (dims * j + i)) & 1;
            *coord |= (bit as u16) << j;
        }
    }
    coords
}

/// Dimension quantization domain spanning all unit boxes of a version (LLR-S1-010..011).
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum DimensionDomain {
    Int { lo: i64, hi: i64 },
    Float { lo: f64, hi: f64 },
}

impl DimensionDomain {
    /// Quantizes an ordering key into an order-preserving 16-bit code in [0, 65535] (LLR-S1-011).
    pub fn quantize(&self, key: OrderingKey) -> u16 {
        match (*self, key) {
            (DimensionDomain::Int { lo, hi }, OrderingKey::Int(v)) => {
                if hi == lo {
                    0
                } else {
                    let v_128 = v as i128;
                    let lo_128 = lo as i128;
                    let hi_128 = hi as i128;
                    if v_128 <= lo_128 {
                        0
                    } else if v_128 >= hi_128 {
                        65535
                    } else {
                        let num = (v_128 - lo_128) * 65535;
                        let den = hi_128 - lo_128;
                        let q = num / den;
                        q.clamp(0, 65535) as u16
                    }
                }
            }
            (DimensionDomain::Float { lo, hi }, OrderingKey::Float(v)) => {
                if (hi - lo).abs() < f64::EPSILON || hi <= lo || v <= lo {
                    0
                } else if v >= hi {
                    65535
                } else {
                    let q = ((v - lo) / (hi - lo) * 65535.0).floor();
                    q.clamp(0.0, 65535.0) as u16
                }
            }
            _ => 0,
        }
    }
}

/// Single unit bounding box in transformed ordering key space (LLR-S1-032).
#[derive(Clone, Debug, PartialEq)]
pub struct UnitBox {
    pub unit_id: String,
    pub dims: Vec<(Option<OrderingKey>, Option<OrderingKey>)>,
}

/// Execution statistics for a single clique (LLR-S1-035, AEG-SPA-010).
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CliqueStats {
    pub evaluated: u64,
    pub proven_void: u64,
    pub candidates_scanned: u64,
}

impl CliqueStats {
    /// Returns the knockout ratio (proven_void / evaluated).
    pub fn knockout_ratio(&self) -> f64 {
        if self.evaluated == 0 {
            0.0
        } else {
            self.proven_void as f64 / self.evaluated as f64
        }
    }
}

/// Augmented 1D interval index over Morton codes for a clique (LLR-S1-030..032).
#[derive(Clone, Debug, PartialEq)]
pub struct CliqueIntervalIndex {
    pub columns: Vec<String>,
    pub domains: Vec<DimensionDomain>,
    pub starts: Vec<u64>,
    pub ends: Vec<u64>,
    pub unit_indices: Vec<u32>,
    pub max_end: Vec<u64>,
    pub unit_boxes: Vec<UnitBox>,
}

impl CliqueIntervalIndex {
    /// Queries the Morton interval index for all candidate units containing point code `z` (LLR-S1-031).
    pub fn query_candidates(&self, z: u64) -> Vec<u32> {
        if self.starts.is_empty() || z < self.starts[0] {
            return Vec::new();
        }

        let partition = self.starts.partition_point(|&s| s <= z);
        if partition == 0 {
            return Vec::new();
        }
        let idx = partition - 1;

        let mut candidates = Vec::new();
        let mut i = idx;
        loop {
            if self.max_end[i] < z {
                break;
            }
            if self.ends[i] >= z {
                candidates.push(self.unit_indices[i]);
            }
            if i == 0 {
                break;
            }
            i -= 1;
        }
        candidates
    }

    /// Evaluates whether a point is in a spatial void on this clique (LLR-S1-031..032).
    /// Returns `(is_void, candidates_scanned)`.
    pub fn evaluate_point(&self, point: &[OrderingKey]) -> (bool, usize) {
        if point.len() != self.columns.len()
            || self.starts.is_empty()
            || self.unit_boxes.is_empty()
        {
            return (false, 0);
        }

        // 0. Global domain check (LLR-S1-011, Defect D1):
        // If coordinate lies strictly outside the global bounding domain of all historical boxes,
        // it is impossible for any unit box to contain it. Reject immediately as spatial void.
        for (i, &pt) in point.iter().enumerate() {
            match (self.domains[i], pt) {
                (DimensionDomain::Int { lo, hi }, OrderingKey::Int(v)) => {
                    if v < lo || v > hi {
                        return (true, 0);
                    }
                }
                (DimensionDomain::Float { lo, hi }, OrderingKey::Float(v)) => {
                    if v < lo || v > hi {
                        return (true, 0);
                    }
                }
                _ => {}
            }
        }

        // 1. Quantize coordinates
        let mut coords = Vec::with_capacity(point.len());
        for (i, &pt) in point.iter().enumerate() {
            coords.push(self.domains[i].quantize(pt));
        }

        // 2. Compute point Morton code
        let z = morton_encode(&coords);

        // 3. Morton interval filter (LLR-S1-031)
        let candidates = self.query_candidates(z);
        let candidates_count = candidates.len();

        if candidates.is_empty() {
            return (true, 0);
        }

        // 4. Refine step: exact bounding box check (LLR-S1-032)
        for &u_idx in &candidates {
            let u_box = &self.unit_boxes[u_idx as usize];
            let mut inside = true;
            for (dim, &pt) in point.iter().enumerate() {
                let (min_b, max_b) = &u_box.dims[dim];
                if let Some(min_val) = min_b {
                    if pt < *min_val {
                        inside = false;
                        break;
                    }
                }
                if let Some(max_val) = max_b {
                    if pt > *max_val {
                        inside = false;
                        break;
                    }
                }
            }
            if inside {
                // Point is contained in this unit box! Not void on this clique.
                return (false, candidates_count);
            }
        }

        // Point was in Morton intervals (e.g. Cartesian spoof) but outside all exact boxes!
        (true, candidates_count)
    }
}

/// Unit bounds input representation.
#[derive(Clone, Debug, PartialEq)]
pub struct UnitBounds {
    pub unit_id: String,
    pub row_count: Option<i64>,
    pub bounds: HashMap<String, (Option<Value>, Option<Value>)>,
}

/// Complete Stage 1 Spatial Void Gate (AEG-SPA-001..010).
#[derive(Clone, Debug, PartialEq)]
pub struct Stage1Index {
    pub watermark: Watermark,
    pub coverage_ok: bool,
    pub cliques: Vec<CliqueIntervalIndex>,
    pub stats: Vec<CliqueStats>,
    pub raw_units: Vec<UnitBounds>,
}

impl Stage1Index {
    /// Creates an empty Stage1Index when Stage 1 is disabled or bounds are unavailable.
    pub fn empty() -> Self {
        Self {
            watermark: Watermark::default(),
            coverage_ok: false,
            cliques: Vec::new(),
            stats: Vec::new(),
            raw_units: Vec::new(),
        }
    }

    /// Whether Stage 1 is available and fresh for a given sequence (LLR-S1-001..002).
    pub fn is_fresh(&self, current_sequence: u64) -> bool {
        self.coverage_ok && self.watermark.sequence == current_sequence
    }

    /// Builds a Stage1Index from raw unit bounds and active policy (LLR-S1-010..030).
    pub fn from_unit_bounds(
        policy: &Policy,
        units: Vec<UnitBounds>,
        watermark: Watermark,
        coverage_ok: bool,
    ) -> Result<Self, CoreError> {
        if !coverage_ok || !policy.stage1.enabled || policy.stage1.cliques.is_empty() {
            return Ok(Self {
                watermark,
                coverage_ok,
                cliques: Vec::new(),
                stats: Vec::new(),
                raw_units: units,
            });
        }

        let mut qi_map = HashMap::new();
        for qi in &policy.quasi_identifiers {
            qi_map.insert(qi.column.as_str(), qi);
        }

        let mut clique_indices = Vec::with_capacity(policy.stage1.cliques.len());
        let mut stats = Vec::with_capacity(policy.stage1.cliques.len());

        for clique in &policy.stage1.cliques {
            let num_dims = clique.len();
            assert!(
                (1..=3).contains(&num_dims),
                "Clique must have 1 to 3 dimensions"
            );

            // 1. Transform unit bounds through normalization and generalization (LLR-S1-010)
            let mut unit_boxes = Vec::with_capacity(units.len());
            for unit in &units {
                let mut dims = Vec::with_capacity(num_dims);
                for col in clique {
                    let qi = qi_map.get(col.as_str()).ok_or_else(|| {
                        CoreError::schema_mismatch(col, "Clique member not in policy QIs")
                    })?;
                    let (raw_min, raw_max) = unit.bounds.get(col).cloned().unwrap_or((None, None));

                    let min_key = match raw_min {
                        Some(val) => {
                            let norm = normalize_value(&val, qi.normalize.as_ref())?;
                            let gen = generalize_value(&norm, qi.generalize.as_ref())?;
                            gen.ordering_key()
                        }
                        None => None,
                    };

                    let max_key = match raw_max {
                        Some(val) => {
                            let norm = normalize_value(&val, qi.normalize.as_ref())?;
                            let gen = generalize_value(&norm, qi.generalize.as_ref())?;
                            gen.ordering_key()
                        }
                        None => None,
                    };

                    dims.push((min_key, max_key));
                }
                unit_boxes.push(UnitBox {
                    unit_id: unit.unit_id.clone(),
                    dims,
                });
            }

            // 2. Compute lo and hi domain per clique dimension (LLR-S1-010)
            let mut domains = Vec::with_capacity(num_dims);
            for d in 0..num_dims {
                let qi = qi_map[clique[d].as_str()];
                let is_float = matches!(
                    qi.qi_type,
                    crate::policy::QiType::Float | crate::policy::QiType::Decimal
                );

                if !is_float {
                    let mut min_int = i64::MAX;
                    let mut max_int = i64::MIN;
                    for u_box in &unit_boxes {
                        if let Some(OrderingKey::Int(v)) = u_box.dims[d].0 {
                            min_int = min_int.min(v);
                        }
                        if let Some(OrderingKey::Int(v)) = u_box.dims[d].1 {
                            max_int = max_int.max(v);
                        }
                    }
                    if min_int == i64::MAX {
                        min_int = 0;
                    }
                    if max_int == i64::MIN {
                        max_int = min_int;
                    }
                    domains.push(DimensionDomain::Int {
                        lo: min_int,
                        hi: max_int,
                    });
                } else {
                    let mut min_flt = f64::MAX;
                    let mut max_flt = f64::MIN;
                    for u_box in &unit_boxes {
                        if let Some(OrderingKey::Float(v)) = u_box.dims[d].0 {
                            min_flt = min_flt.min(v);
                        }
                        if let Some(OrderingKey::Float(v)) = u_box.dims[d].1 {
                            max_flt = max_flt.max(v);
                        }
                    }
                    if min_flt == f64::MAX {
                        min_flt = 0.0;
                    }
                    if max_flt == f64::MIN {
                        max_flt = min_flt;
                    }
                    domains.push(DimensionDomain::Float {
                        lo: min_flt,
                        hi: max_flt,
                    });
                }
            }

            // 3. Compute Morton intervals for each unit box (LLR-S1-020..021)
            let mut intervals = Vec::with_capacity(unit_boxes.len());
            for (u_idx, u_box) in unit_boxes.iter().enumerate() {
                let mut min_coords = Vec::with_capacity(num_dims);
                let mut max_coords = Vec::with_capacity(num_dims);
                for (d, domain) in domains.iter().enumerate().take(num_dims) {
                    let min_q = match u_box.dims[d].0 {
                        Some(k) => domain.quantize(k),
                        None => 0,
                    };
                    let max_q = match u_box.dims[d].1 {
                        Some(k) => domain.quantize(k),
                        None => 65535,
                    };
                    min_coords.push(min_q);
                    max_coords.push(max_q);
                }
                let start_z = morton_encode(&min_coords);
                let end_z = morton_encode(&max_coords);
                intervals.push((start_z, end_z, u_idx as u32));
            }

            // 4. Sort intervals by start and build augmented max_end array (LLR-S1-030)
            intervals.sort_by_key(|item| item.0);

            let mut starts = Vec::with_capacity(intervals.len());
            let mut ends = Vec::with_capacity(intervals.len());
            let mut unit_indices = Vec::with_capacity(intervals.len());
            let mut max_end = Vec::with_capacity(intervals.len());

            let mut running_max = 0u64;
            for (s, e, u_idx) in intervals {
                starts.push(s);
                ends.push(e);
                unit_indices.push(u_idx);
                running_max = running_max.max(e);
                max_end.push(running_max);
            }

            clique_indices.push(CliqueIntervalIndex {
                columns: clique.clone(),
                domains,
                starts,
                ends,
                unit_indices,
                max_end,
                unit_boxes,
            });
            stats.push(CliqueStats::default());
        }

        Ok(Self {
            watermark,
            coverage_ok,
            cliques: clique_indices,
            stats,
            raw_units: units,
        })
    }

    /// Ingests bounds from an Arrow RecordBatch (LLR-S1-010).
    pub fn from_record_batch(
        policy: &Policy,
        batch: &RecordBatch,
        watermark: Watermark,
        coverage_ok: bool,
    ) -> Result<Self, CoreError> {
        let schema = batch.schema();
        let num_rows = batch.num_rows();

        let unit_id_idx = schema.index_of("unit_id").map_err(|_| {
            CoreError::schema_mismatch("unit_id", "Missing unit_id column in bounds table")
        })?;
        let unit_id_col = batch.column(unit_id_idx);
        let str_arr = unit_id_col
            .as_string_opt::<i32>()
            .ok_or_else(|| CoreError::schema_mismatch("unit_id", "unit_id must be string"))?;

        let row_count_idx = schema.index_of("row_count").ok();
        let row_count_arr = row_count_idx.and_then(|idx| {
            batch
                .column(idx)
                .as_primitive_opt::<arrow_array::types::Int64Type>()
        });

        // Read min and max columns for each QI
        let mut min_cols: HashMap<String, Vec<Result<Value, CoreError>>> = HashMap::new();
        let mut max_cols: HashMap<String, Vec<Result<Value, CoreError>>> = HashMap::new();

        for qi in &policy.quasi_identifiers {
            let min_col_name = format!("{}__min", qi.column);
            let max_col_name = format!("{}__max", qi.column);

            if let Ok(idx) = schema.index_of(&min_col_name) {
                let vals = ingest_array_column(batch.column(idx), qi.qi_type, &min_col_name)?;
                min_cols.insert(qi.column.clone(), vals);
            }
            if let Ok(idx) = schema.index_of(&max_col_name) {
                let vals = ingest_array_column(batch.column(idx), qi.qi_type, &max_col_name)?;
                max_cols.insert(qi.column.clone(), vals);
            }
        }

        let mut units = Vec::with_capacity(num_rows);
        for row in 0..num_rows {
            let unit_id = str_arr.value(row).to_string();
            let row_count = row_count_arr.and_then(|arr| {
                if arr.is_null(row) {
                    None
                } else {
                    Some(arr.value(row))
                }
            });

            let mut bounds = HashMap::new();
            for qi in &policy.quasi_identifiers {
                let min_val = min_cols
                    .get(&qi.column)
                    .and_then(|col| col.get(row))
                    .and_then(|res| res.as_ref().ok())
                    .cloned();
                let max_val = max_cols
                    .get(&qi.column)
                    .and_then(|col| col.get(row))
                    .and_then(|res| res.as_ref().ok())
                    .cloned();
                bounds.insert(qi.column.clone(), (min_val, max_val));
            }
            units.push(UnitBounds {
                unit_id,
                row_count,
                bounds,
            });
        }

        Self::from_unit_bounds(policy, units, watermark, coverage_ok)
    }

    /// Evaluates Stage 1 for a class candidate values against all cliques without mutating stats.
    pub fn check_void(&self, values: &HashMap<String, Value>) -> bool {
        if !self.coverage_ok || self.cliques.is_empty() {
            return false;
        }

        for clique_index in &self.cliques {
            let mut has_null = false;
            let mut pt_keys = Vec::with_capacity(clique_index.columns.len());
            for col in &clique_index.columns {
                match values.get(col) {
                    Some(val) => {
                        if val.is_null() {
                            has_null = true;
                            break;
                        }
                        match val.ordering_key() {
                            Some(k) => pt_keys.push(k),
                            None => {
                                has_null = true;
                                break;
                            }
                        }
                    }
                    None => {
                        has_null = true;
                        break;
                    }
                }
            }

            if has_null {
                continue;
            }

            let (is_void, _scanned) = clique_index.evaluate_point(&pt_keys);
            if is_void {
                return true;
            }
        }

        false
    }

    /// Evaluates Stage 1 for a class candidate values against all cliques (LLR-S1-033..034).
    /// `values` is a map or slice from column name to evaluated `Value`.
    /// Returns `true` if Stage 1 proves `c_hist = 0` (void), `false` otherwise.
    pub fn proves_void(&mut self, values: &HashMap<String, Value>) -> bool {
        if !self.coverage_ok || self.cliques.is_empty() {
            return false;
        }

        for (c_idx, clique_index) in self.cliques.iter().enumerate() {
            // Check if any dimension is Null (LLR-S1-033)
            let mut has_null = false;
            let mut pt_keys = Vec::with_capacity(clique_index.columns.len());
            for col in &clique_index.columns {
                match values.get(col) {
                    Some(val) => {
                        if val.is_null() {
                            has_null = true;
                            break;
                        }
                        match val.ordering_key() {
                            Some(k) => pt_keys.push(k),
                            None => {
                                has_null = true;
                                break;
                            }
                        }
                    }
                    None => {
                        has_null = true;
                        break;
                    }
                }
            }

            if has_null {
                // Cannot prove on this clique (LLR-S1-033)
                continue;
            }

            // Evaluate on this clique
            self.stats[c_idx].evaluated += 1;
            let (is_void, scanned) = clique_index.evaluate_point(&pt_keys);
            self.stats[c_idx].candidates_scanned += scanned as u64;

            if is_void {
                self.stats[c_idx].proven_void += 1;
                // Any clique proving void proves c_hist = 0 (LLR-S1-034)!
                return true;
            }
        }

        false
    }

    /// Incremental extension with admitted rows bounding box (LLR-S1-003).
    pub fn extend_with_box(
        &mut self,
        policy: &Policy,
        unit_id: String,
        box_bounds: HashMap<String, (Option<Value>, Option<Value>)>,
        new_watermark: Watermark,
    ) -> Result<(), CoreError> {
        self.raw_units.push(UnitBounds {
            unit_id,
            row_count: None,
            bounds: box_bounds,
        });
        let raw = std::mem::take(&mut self.raw_units);
        let updated = Self::from_unit_bounds(policy, raw, new_watermark, self.coverage_ok)?;
        self.watermark = updated.watermark;
        self.cliques = updated.cliques;
        self.raw_units = updated.raw_units;
        Ok(())
    }
}

/// Computes the column bounding box for a RecordBatch according to policy quasi-identifiers.
pub fn compute_batch_bounds(
    batch: &RecordBatch,
    policy: &Policy,
) -> HashMap<String, (Option<Value>, Option<Value>)> {
    let mut bounds = HashMap::new();
    let num_rows = batch.num_rows();
    if num_rows == 0 {
        return bounds;
    }
    for qi in &policy.quasi_identifiers {
        if let Ok(idx) = batch.schema().index_of(&qi.column) {
            if let Ok(vals) = ingest_array_column(batch.column(idx), qi.qi_type, &qi.column) {
                let mut min_val: Option<Value> = None;
                let mut max_val: Option<Value> = None;
                for v_res in vals {
                    if let Ok(v) = v_res {
                        if !v.is_null() && v.ordering_key().is_some() {
                            min_val = match min_val {
                                None => Some(v.clone()),
                                Some(curr) => Some(if v < curr { v.clone() } else { curr }),
                            };
                            max_val = match max_val {
                                None => Some(v.clone()),
                                Some(curr) => Some(if v > curr { v.clone() } else { curr }),
                            };
                        }
                    }
                }
                bounds.insert(qi.column.clone(), (min_val, max_val));
            }
        }
    }
    bounds
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_morton_encoding_roundtrip_1d_2d_3d() {
        // 1D roundtrip
        let x1 = 12345u16;
        let z1 = morton_encode(&[x1]);
        assert_eq!(morton_decode(z1, 1), vec![x1]);

        // 2D roundtrip
        let coords_2d = [500u16, 65000u16];
        let z2 = morton_encode(&coords_2d);
        assert_eq!(morton_decode(z2, 2), coords_2d);

        // 3D roundtrip
        let coords_3d = [0u16, 32768u16, 65535u16];
        let z3 = morton_encode(&coords_3d);
        assert_eq!(morton_decode(z3, 3), coords_3d);
    }

    #[test]
    fn test_morton_box_interval_monotonicity() {
        // For any box and point inside it, z(min) <= z(point) <= z(max)
        let min_corner = [1000u16, 2000u16];
        let max_corner = [5000u16, 8000u16];
        let point = [3000u16, 4500u16];

        let z_min = morton_encode(&min_corner);
        let z_max = morton_encode(&max_corner);
        let z_pt = morton_encode(&point);

        assert!(
            z_min <= z_pt && z_pt <= z_max,
            "Point Morton code must lie inside box interval"
        );
    }

    #[test]
    fn test_scenario_s15_cartesian_spoof_refine_step() {
        // S15: Cartesian spoof: point inside a row group's Morton interval but outside its box.
        // Refine step proves void.
        let policy_json = r#"{
            "policy_version": "1.0.0",
            "status": "draft",
            "table": {"adapter": "duckdb", "name": "t"},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": 5,
            "subject_model": "EVENT",
            "event_attestation": {"attested_by": "s", "attested_at": "2026-10-15T00:00:00Z", "reason": "r"},
            "quasi_identifiers": [
                {"column": "age", "type": "integer"},
                {"column": "score", "type": "integer"}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": [],
            "stage1": {
                "enabled": true,
                "cliques": [["age", "score"]]
            }
        }"#;
        let policy = crate::parse_and_validate_policy(policy_json).unwrap();

        // Unit box: [0, 10] x [0, 10]
        let mut bounds = HashMap::new();
        bounds.insert(
            "age".to_string(),
            (Some(Value::int(0)), Some(Value::int(10))),
        );
        bounds.insert(
            "score".to_string(),
            (Some(Value::int(0)), Some(Value::int(10))),
        );

        let unit = UnitBounds {
            unit_id: "rg_001".to_string(),
            row_count: Some(100),
            bounds,
        };

        let mut stage1 =
            Stage1Index::from_unit_bounds(&policy, vec![unit], Watermark::new(1, "W1"), true)
                .unwrap();

        // Point inside box: (5, 5) -> proves_void is false
        let mut pt_inside = HashMap::new();
        pt_inside.insert("age".to_string(), Value::int(5));
        pt_inside.insert("score".to_string(), Value::int(5));
        assert!(!stage1.proves_void(&pt_inside));

        // Point outside box: (12, 5) -> age > 10, outside box!
        // Morton interval test might return rg_001 as candidate, but refine rejects containment!
        let mut pt_spoof = HashMap::new();
        pt_spoof.insert("age".to_string(), Value::int(12));
        pt_spoof.insert("score".to_string(), Value::int(5));
        assert!(
            stage1.proves_void(&pt_spoof),
            "S15: Refine step must prove void for spoof"
        );
    }

    #[test]
    fn test_stale_bounds_check_llr_s1_002() {
        let policy_json = r#"{
            "policy_version": "1.0.0",
            "status": "draft",
            "table": {"adapter": "duckdb", "name": "t"},
            "integration_mode": "SDK",
            "mode": "SHADOW",
            "k": 5,
            "subject_model": "EVENT",
            "event_attestation": {"attested_by": "s", "attested_at": "2026-10-15T00:00:00Z", "reason": "r"},
            "quasi_identifiers": [
                {"column": "age", "type": "integer"}
            ],
            "identifiers": [],
            "operational_columns": [],
            "sensitive_columns": [],
            "stage1": {
                "enabled": true,
                "cliques": [["age"]]
            }
        }"#;
        let policy = crate::parse_and_validate_policy(policy_json).unwrap();

        let stage1 =
            Stage1Index::from_unit_bounds(&policy, Vec::new(), Watermark::new(5, "W_SEQ_5"), true)
                .unwrap();

        // Sequence matches 5 -> fresh
        assert!(stage1.is_fresh(5));
        // Sequence mismatch (e.g. engine is at 6) -> stale!
        assert!(!stage1.is_fresh(6));
        assert!(!stage1.is_fresh(4));

        // Coverage ok = false -> not fresh even if sequence matches
        let stage1_uncovered =
            Stage1Index::from_unit_bounds(&policy, Vec::new(), Watermark::new(5, "W_SEQ_5"), false)
                .unwrap();
        assert!(!stage1_uncovered.is_fresh(5));
    }

    proptest::proptest! {
        #[test]
        fn proptest_morton_encoding_roundtrip(
            x in 0u16..=65535,
            y in 0u16..=65535,
            z in 0u16..=65535,
        ) {
            let coords_2d = [x, y];
            let z2 = morton_encode(&coords_2d);
            proptest::prop_assert_eq!(morton_decode(z2, 2), coords_2d);

            let coords_3d = [x, y, z];
            let z3 = morton_encode(&coords_3d);
            proptest::prop_assert_eq!(morton_decode(z3, 3), coords_3d);
        }

        #[test]
        fn proptest_no_false_voids_against_brute_force(
            u_min in 0i64..50,
            u_max_delta in 1i64..50,
            pt in 0i64..100,
        ) {
            let u_max = u_min + u_max_delta;
            let policy_json = r#"{
                "policy_version": "1.0.0",
                "status": "draft",
                "table": {"adapter": "duckdb", "name": "t"},
                "integration_mode": "SDK",
                "mode": "SHADOW",
                "k": 5,
                "subject_model": "EVENT",
                "event_attestation": {"attested_by": "s", "attested_at": "2026-10-15T00:00:00Z", "reason": "r"},
                "quasi_identifiers": [
                    {"column": "age", "type": "integer"}
                ],
                "identifiers": [],
                "operational_columns": [],
                "sensitive_columns": [],
                "stage1": {
                    "enabled": true,
                    "cliques": [["age"]]
                }
            }"#;
            let policy = crate::parse_and_validate_policy(policy_json).unwrap();

            let mut bounds = HashMap::new();
            bounds.insert(
                "age".to_string(),
                (Some(Value::int(u_min)), Some(Value::int(u_max))),
            );

            let unit = UnitBounds {
                unit_id: "u1".to_string(),
                row_count: Some(10),
                bounds,
            };

            let mut stage1 = Stage1Index::from_unit_bounds(
                &policy,
                vec![unit],
                Watermark::new(1, "W1"),
                true,
            ).unwrap();

            let mut pt_vals = HashMap::new();
            pt_vals.insert("age".to_string(), Value::int(pt));

            let brute_force_inside = pt >= u_min && pt <= u_max;
            let proves_void = stage1.proves_void(&pt_vals);

            // Proves void MUST NEVER be true if point is inside brute-force box!
            // No false voids!
            if brute_force_inside {
                proptest::prop_assert!(!proves_void, "No false voids: point is inside brute force box!");
            } else {
                proptest::prop_assert!(proves_void, "Point is outside box, must prove void!");
            }
        }
    }
}

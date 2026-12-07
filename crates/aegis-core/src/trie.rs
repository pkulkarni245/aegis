//! Stage 2 prefix trie layout, operations, memory accounting, and ceiling (LLR-TRIE-001..007, AEG-IDX-001..003, -006, -007).

use hashbrown::HashMap;
use serde::{Deserialize, Serialize};
use smallvec::SmallVec;

use crate::class_key::ClassKey;
use crate::entity::EntityBookkeeper;
use crate::error::CoreError;

/// Storage watermark indicating commit sequence and storage version (LLR-S1-002, LLR-BLD-005).
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize, Default)]
pub struct Watermark {
    pub sequence: u64,
    pub storage_version: String,
}

impl Watermark {
    pub fn new(sequence: u64, storage_version: impl Into<String>) -> Self {
        Self {
            sequence,
            storage_version: storage_version.into(),
        }
    }
}

/// Adaptive inner trie node (LLR-TRIE-002, AEG-IDX-003).
/// Uses sorted vectors for fanout <= 32, converting to HashMap on inserting the 33rd key.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub enum Node {
    /// Sorted keys, children aligned by index. Used while fanout <= 32.
    Small { keys: Vec<u32>, children: Vec<u32> },
    /// Fanout > 32.
    Large { map: HashMap<u32, u32> },
}

impl Default for Node {
    fn default() -> Self {
        Self::new()
    }
}

impl Node {
    pub fn new() -> Self {
        Node::Small {
            keys: Vec::new(),
            children: Vec::new(),
        }
    }

    /// Looks up child ID without allocating.
    #[inline]
    pub fn get_child(&self, key: u32) -> Option<u32> {
        match self {
            Node::Small { keys, children } => match keys.binary_search(&key) {
                Ok(idx) => Some(children[idx]),
                Err(_) => None,
            },
            Node::Large { map } => map.get(&key).copied(),
        }
    }

    /// Inserts child ID, converting Small to Large on the 33rd key (LLR-TRIE-002).
    pub fn insert_child(&mut self, key: u32, child: u32) {
        match self {
            Node::Small { keys, children } => match keys.binary_search(&key) {
                Ok(idx) => {
                    children[idx] = child;
                }
                Err(idx) => {
                    if keys.len() < 32 {
                        keys.insert(idx, key);
                        children.insert(idx, child);
                    } else {
                        // 33rd key triggers conversion to Large (LLR-TRIE-002)
                        let mut map = HashMap::with_capacity(33);
                        for (&k, &c) in keys.iter().zip(children.iter()) {
                            map.insert(k, c);
                        }
                        map.insert(key, child);
                        *self = Node::Large { map };
                    }
                }
            },
            Node::Large { map } => {
                map.insert(key, child);
            }
        }
    }

    /// Capacity-based memory size of this node in bytes.
    #[inline]
    pub fn memory_bytes(&self) -> usize {
        match self {
            Node::Small { keys, children } => {
                keys.capacity() * std::mem::size_of::<u32>()
                    + children.capacity() * std::mem::size_of::<u32>()
            }
            Node::Large { map } => map.capacity() * (std::mem::size_of::<(u32, u32)>() + 1),
        }
    }

    /// Number of edges / children in this node.
    #[inline]
    pub fn len(&self) -> usize {
        match self {
            Node::Small { keys, .. } => keys.len(),
            Node::Large { map } => map.len(),
        }
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

/// Prefix trie holding exact counts per equivalence class (AEG-IDX-001..003, LLR-TRIE-001..007).
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Trie {
    level_order: Vec<usize>, // level -> policy QI index, ascending distinct count at build
    nodes: Vec<Node>,        // arena; NodeId = u32 index
    node_heap_bytes: usize,  // running sum of node.memory_bytes() across nodes
    leaf_counts: Vec<u32>,   // LeafId = u32 index; count per class (rows or distinct entities)
    root: u32,
    classes: u64, // leaves with count > 0
    watermark: Watermark,
    last_decrement_version: Option<Watermark>,
    max_memory_bytes: usize,
    saturated: bool,
    entity_bookkeeper: Option<EntityBookkeeper>,
    #[serde(default)]
    sensitive_sketches: Vec<SmallVec<[(u32, u32); 4]>>,
}

impl Trie {
    /// Creates a new Trie with depth d and specified level_order and memory ceiling (EVENT model).
    pub fn new(level_order: Vec<usize>, max_memory_bytes: usize) -> Self {
        let nodes = vec![Node::new()];
        Self {
            level_order,
            nodes,
            node_heap_bytes: 0,
            leaf_counts: Vec::new(),
            root: 0,
            classes: 0,
            watermark: Watermark::default(),
            last_decrement_version: None,
            max_memory_bytes,
            saturated: false,
            entity_bookkeeper: None,
            sensitive_sketches: Vec::new(),
        }
    }

    /// Creates a new Trie with ENTITY bookkeeping enabled (AEG-IDX-004, LLR-ENT-002).
    pub fn new_entity(level_order: Vec<usize>, max_memory_bytes: usize) -> Self {
        let mut trie = Self::new(level_order, max_memory_bytes);
        trie.entity_bookkeeper = Some(EntityBookkeeper::new());
        trie
    }

    #[inline]
    pub fn is_entity_model(&self) -> bool {
        self.entity_bookkeeper.is_some()
    }

    #[inline]
    pub fn entity_bookkeeper(&self) -> Option<&EntityBookkeeper> {
        self.entity_bookkeeper.as_ref()
    }

    #[inline]
    pub fn entity_bookkeeper_mut(&mut self) -> Option<&mut EntityBookkeeper> {
        self.entity_bookkeeper.as_mut()
    }

    /// Number of quasi-identifiers / trie depth d.
    #[inline]
    pub fn d(&self) -> usize {
        self.level_order.len()
    }

    #[inline]
    pub fn level_order(&self) -> &[usize] {
        &self.level_order
    }

    #[inline]
    pub fn classes(&self) -> u64 {
        self.classes
    }

    #[inline]
    pub fn watermark(&self) -> &Watermark {
        &self.watermark
    }

    #[inline]
    pub fn set_watermark(&mut self, wm: Watermark) {
        self.watermark = wm;
    }

    #[inline]
    pub fn last_decrement_version(&self) -> Option<&Watermark> {
        self.last_decrement_version.as_ref()
    }

    #[inline]
    pub fn set_last_decrement_version(&mut self, wm: Option<Watermark>) {
        self.last_decrement_version = wm;
    }

    #[inline]
    pub fn is_saturated(&self) -> bool {
        self.saturated
    }

    #[inline]
    pub fn set_saturated(&mut self, saturated: bool) {
        self.saturated = saturated;
    }

    #[inline]
    pub fn max_memory_bytes(&self) -> usize {
        self.max_memory_bytes
    }

    #[inline]
    pub fn set_max_memory_bytes(&mut self, bytes: usize) {
        self.max_memory_bytes = bytes;
    }

    /// Lookup historical count for a class key in policy order (LLR-TRIE-003).
    /// Returns 0 when any edge is missing; never allocates.
    #[inline]
    pub fn lookup(&self, key: &ClassKey) -> u32 {
        let d = self.d();
        if key.len() != d || d == 0 {
            return 0;
        }

        let mut curr_node = self.root as usize;
        for (lvl, &qi_idx) in self.level_order.iter().enumerate() {
            let code = key[qi_idx];
            let child = match self.nodes[curr_node].get_child(code) {
                Some(c) => c,
                None => return 0,
            };

            if lvl == d - 1 {
                return self.leaf_counts[child as usize];
            } else {
                curr_node = child as usize;
            }
        }

        0
    }

    /// Lookup leaf ID for a class key, if it exists.
    #[inline]
    pub fn lookup_leaf_id(&self, key: &ClassKey) -> Option<u32> {
        let d = self.d();
        if key.len() != d || d == 0 {
            return None;
        }

        let mut curr_node = self.root as usize;
        for (lvl, &qi_idx) in self.level_order.iter().enumerate() {
            let code = key[qi_idx];
            let child = self.nodes[curr_node].get_child(code)?;
            if lvl == d - 1 {
                return Some(child);
            } else {
                curr_node = child as usize;
            }
        }

        None
    }

    /// Read count of a leaf by LeafId.
    #[inline]
    pub fn leaf_count(&self, leaf_id: u32) -> u32 {
        self.leaf_counts[leaf_id as usize]
    }

    /// Records a sensitive-attribute value occurrence at the given class key's leaf.
    pub fn record_sensitive_count(&mut self, key: &ClassKey, sens_code: u32, delta: u32) {
        if delta == 0 {
            return;
        }
        if let Some(leaf_id) = self.lookup_leaf_id(key) {
            let idx = leaf_id as usize;
            if self.sensitive_sketches.len() <= idx {
                self.sensitive_sketches.resize_with(idx + 1, SmallVec::new);
            }
            let sketch = &mut self.sensitive_sketches[idx];
            for (code, cnt) in sketch.iter_mut() {
                if *code == sens_code {
                    *cnt += delta;
                    return;
                }
            }
            sketch.push((sens_code, delta));
        }
    }

    /// Returns sensitive-value `(code, count)` frequency sketch for a class key if tracked.
    pub fn leaf_sensitive_counts(&self, key: &ClassKey) -> Option<&[(u32, u32)]> {
        let leaf_id = self.lookup_leaf_id(key)?;
        self.sensitive_sketches
            .get(leaf_id as usize)
            .map(|sv| sv.as_slice())
    }

    /// Computes effective Shannon l-diversity `exp(H(S))` for a leaf, combining any
    /// additional candidate sensitive counts. Returns `f64::INFINITY` if no sensitive
    /// data has been recorded yet.
    pub fn effective_l_with_candidates(&self, key: &ClassKey, cand_counts: &[(u32, u32)]) -> f64 {
        let mut merged: SmallVec<[(u32, u32); 8]> = SmallVec::new();
        if let Some(hist) = self.leaf_sensitive_counts(key) {
            for &(c, n) in hist {
                merged.push((c, n));
            }
        }
        for &(c, n) in cand_counts {
            if n == 0 {
                continue;
            }
            if let Some(entry) = merged.iter_mut().find(|(ec, _)| *ec == c) {
                entry.1 += n;
            } else {
                merged.push((c, n));
            }
        }
        let total: u64 = merged.iter().map(|&(_, n)| n as u64).sum();
        if total == 0 {
            return f64::INFINITY;
        }
        let total_f = total as f64;
        let mut entropy = 0.0f64;
        for &(_, n) in &merged {
            if n > 0 {
                let p = (n as f64) / total_f;
                entropy -= p * p.ln();
            }
        }
        entropy.exp()
    }

    /// Insert or increment count for a class key (LLR-TRIE-004).
    /// Respects memory ceiling: returns CoreError::MemoryPressure if creating new paths exceeds ceiling.
    pub fn insert_or_add(&mut self, key: &ClassKey, delta: u32) -> Result<u32, CoreError> {
        let d = self.d();
        if key.len() != d {
            return Err(CoreError::InvalidValue(format!(
                "Key length {} does not match trie depth {d}",
                key.len()
            )));
        }

        // 1. If path already exists, update in-place without memory ceiling check
        if let Some(leaf_id) = self.lookup_leaf_id(key) {
            let prev = self.leaf_counts[leaf_id as usize];
            self.leaf_counts[leaf_id as usize] += delta;
            if prev == 0 && self.leaf_counts[leaf_id as usize] > 0 {
                self.classes += 1;
            }
            return Ok(self.leaf_counts[leaf_id as usize]);
        }

        // 2. Path does not exist. Check memory ceiling before inserting new nodes/leaves (LLR-TRIE-007)
        let est_growth = (d + 1) * std::mem::size_of::<Node>() + std::mem::size_of::<u32>() + 64;
        if self.memory_bytes() + est_growth > self.max_memory_bytes {
            self.saturated = true;
            return Err(CoreError::MemoryPressure);
        }

        // 3. Traverse and create missing nodes and leaf
        let mut curr_node = self.root as usize;
        for lvl in 0..d {
            let qi_idx = self.level_order[lvl];
            let code = key[qi_idx];

            if lvl == d - 1 {
                // Leaf level
                let leaf_id = self.leaf_counts.len() as u32;
                self.leaf_counts.push(delta);
                if delta > 0 {
                    self.classes += 1;
                }
                self.insert_node_child(curr_node, code, leaf_id);
                return Ok(delta);
            } else {
                let child = self.nodes[curr_node].get_child(code);
                match child {
                    Some(c) => {
                        curr_node = c as usize;
                    }
                    None => {
                        let next_node_id = self.nodes.len() as u32;
                        self.nodes.push(Node::new());
                        self.insert_node_child(curr_node, code, next_node_id);
                        curr_node = next_node_id as usize;
                    }
                }
            }
        }

        unreachable!("Trie depth loop must terminate at leaf")
    }

    #[inline]
    fn insert_node_child(&mut self, node_idx: usize, key: u32, child: u32) {
        let before = self.nodes[node_idx].memory_bytes();
        self.nodes[node_idx].insert_child(key, child);
        let after = self.nodes[node_idx].memory_bytes();
        self.node_heap_bytes = self.node_heap_bytes - before + after;
    }

    /// Apply batch of class increments atomically with an updated watermark (AEG-IDX-001).
    pub fn apply_increments(
        &mut self,
        deltas: &[(ClassKey, u32)],
        watermark: Watermark,
    ) -> Result<(), CoreError> {
        for (key, delta) in deltas {
            self.insert_or_add(key, *delta)?;
        }
        self.watermark = watermark;
        Ok(())
    }

    /// Decrement count for a class key, saturating at zero (LLR-TRIE-004, AEG-DEL-001).
    pub fn subtract(&mut self, key: &ClassKey, delta: u32) -> u32 {
        if let Some(leaf_id) = self.lookup_leaf_id(key) {
            let count = &mut self.leaf_counts[leaf_id as usize];
            let prev = *count;
            let new_count = prev.saturating_sub(delta);
            *count = new_count;
            if prev > 0 && new_count == 0 {
                self.classes = self.classes.saturating_sub(1);
            }
            new_count
        } else {
            0
        }
    }

    /// Records an entity encounter (entity_id, row_count) for a class key (AEG-IDX-004, LLR-ENT-003).
    /// Leaf count stores distinct entity count for this class.
    /// Returns the updated distinct entity count for the class.
    pub fn insert_entity_encounter(
        &mut self,
        key: &ClassKey,
        entity_id: u128,
        row_count: u32,
    ) -> Result<u32, CoreError> {
        self.insert_entity_encounters(key, &[(entity_id, row_count)])
    }

    /// Records multiple entity encounters for a class key (AEG-IDX-004, LLR-ENT-003).
    /// Leaf count stores distinct entity count for this class.
    /// Returns the updated distinct entity count for the class.
    pub fn insert_entity_encounters(
        &mut self,
        key: &ClassKey,
        entities: &[(u128, u32)],
    ) -> Result<u32, CoreError> {
        let d = self.d();
        if key.len() != d {
            return Err(CoreError::InvalidValue(format!(
                "Key length {} does not match trie depth {d}",
                key.len()
            )));
        }
        if self.entity_bookkeeper.is_none() {
            return Err(CoreError::Internal(
                "Trie does not have ENTITY bookkeeping enabled".to_string(),
            ));
        }
        if entities.is_empty() {
            return Ok(self.lookup(key));
        }

        // 1. If path already exists, update in-place without memory ceiling check
        if let Some(leaf_id) = self.lookup_leaf_id(key) {
            let eb = self.entity_bookkeeper.as_mut().unwrap();
            let mut added_distinct = 0u32;
            for &(entity_id, count) in entities {
                if eb.record_insert(entity_id, leaf_id, count) {
                    added_distinct += 1;
                }
            }
            let prev = self.leaf_counts[leaf_id as usize];
            self.leaf_counts[leaf_id as usize] += added_distinct;
            if prev == 0 && self.leaf_counts[leaf_id as usize] > 0 {
                self.classes += 1;
            }
            return Ok(self.leaf_counts[leaf_id as usize]);
        }

        // 2. Path does not exist. Check memory ceiling before inserting new nodes/leaves
        let est_growth = (d + 1) * std::mem::size_of::<Node>()
            + std::mem::size_of::<u32>()
            + 64
            + entities.len() * (std::mem::size_of::<((u128, u32), u32)>() + 16);
        if self.memory_bytes() + est_growth > self.max_memory_bytes {
            self.saturated = true;
            return Err(CoreError::MemoryPressure);
        }

        // 3. Traverse and create missing nodes and leaf
        let mut curr_node = self.root as usize;
        let mut created_leaf = None;
        for lvl in 0..d {
            let qi_idx = self.level_order[lvl];
            let code = key[qi_idx];

            if lvl == d - 1 {
                let leaf_id = self.leaf_counts.len() as u32;
                self.leaf_counts.push(0);
                self.insert_node_child(curr_node, code, leaf_id);
                created_leaf = Some(leaf_id);
                break;
            } else {
                let child = self.nodes[curr_node].get_child(code);
                match child {
                    Some(c) => {
                        curr_node = c as usize;
                    }
                    None => {
                        let next_node_id = self.nodes.len() as u32;
                        self.nodes.push(Node::new());
                        self.insert_node_child(curr_node, code, next_node_id);
                        curr_node = next_node_id as usize;
                    }
                }
            }
        }

        let leaf_id = created_leaf.expect("Leaf must be created");
        let eb = self.entity_bookkeeper.as_mut().unwrap();
        let mut added_distinct = 0u32;
        for &(entity_id, count) in entities {
            if eb.record_insert(entity_id, leaf_id, count) {
                added_distinct += 1;
            }
        }
        self.leaf_counts[leaf_id as usize] = added_distinct;
        if added_distinct > 0 {
            self.classes += 1;
        }
        Ok(added_distinct)
    }

    /// Decrement entity row count for a class key (AEG-IDX-004).
    /// If an entity's row count in this class drops to 0, leaf distinct-entity count decrements.
    pub fn subtract_entity_encounter(
        &mut self,
        key: &ClassKey,
        entity_id: u128,
        row_count: u32,
    ) -> u32 {
        self.subtract_entity_encounters(key, &[(entity_id, row_count)])
    }

    /// Decrement multiple entity row counts for a class key (AEG-IDX-004).
    pub fn subtract_entity_encounters(&mut self, key: &ClassKey, entities: &[(u128, u32)]) -> u32 {
        if self.entity_bookkeeper.is_none() || entities.is_empty() {
            return self.lookup(key);
        }
        let leaf_id = match self.lookup_leaf_id(key) {
            Some(lid) => lid,
            None => return 0,
        };

        let eb = self.entity_bookkeeper.as_mut().unwrap();
        let mut removed_distinct = 0u32;
        for &(entity_id, count) in entities {
            if eb.record_delete(entity_id, leaf_id, count) {
                removed_distinct += 1;
            }
        }

        let count = &mut self.leaf_counts[leaf_id as usize];
        let prev = *count;
        let new_count = prev.saturating_sub(removed_distinct);
        *count = new_count;
        if prev > 0 && new_count == 0 {
            self.classes = self.classes.saturating_sub(1);
        }
        new_count
    }

    /// Evaluates admission for a class under ENTITY subject model (LLR-ENT-004).
    /// `batch_entities` are entity IDs in the candidate batch for this class.
    /// Returns (admitted, historical_count, new_entities_count).
    pub fn evaluate_class_entity_admission(
        &self,
        key: &ClassKey,
        batch_entities: &[u128],
        k: u32,
    ) -> (bool, u32, usize) {
        let mut unique: SmallVec<[u128; 8]> = SmallVec::from_slice(batch_entities);
        unique.sort_unstable();
        unique.dedup();
        let cand_distinct = unique.len();

        if cand_distinct as u32 >= k {
            // Short-circuit (LLR-ENT-004)
            let hist = self.lookup(key);
            return (true, hist, cand_distinct);
        }

        let leaf_id = self.lookup_leaf_id(key);
        match (leaf_id, &self.entity_bookkeeper) {
            (Some(lid), Some(eb)) => {
                let hist = self.leaf_counts[lid as usize];
                let new_entities_count = unique.iter().filter(|&&e| !eb.has_entity(e, lid)).count();
                let admitted = (hist + new_entities_count as u32) >= k;
                (admitted, hist, new_entities_count)
            }
            _ => {
                let hist = 0;
                let new_entities_count = cand_distinct;
                let admitted = (new_entities_count as u32) >= k;
                (admitted, hist, new_entities_count)
            }
        }
    }

    /// Apply batch of class entity increments atomically with an updated watermark (AEG-IDX-001, AEG-IDX-004).
    pub fn apply_entity_increments(
        &mut self,
        deltas: &[(ClassKey, Vec<(u128, u32)>)],
        watermark: Watermark,
    ) -> Result<(), CoreError> {
        for (key, entities) in deltas {
            self.insert_entity_encounters(key, entities)?;
        }
        self.watermark = watermark;
        Ok(())
    }

    /// Sums leaf counts under a given prefix by traversal (LLR-TRIE-005).
    /// Prefix specifies codes for levels 0..prefix.len()-1 in level order.
    pub fn prefix_count(&self, prefix: &[u32]) -> u64 {
        let d = self.d();
        if prefix.len() > d || d == 0 {
            return 0;
        }

        let mut curr_node = self.root as usize;
        for (lvl, &code) in prefix.iter().enumerate() {
            let child = match self.nodes[curr_node].get_child(code) {
                Some(c) => c,
                None => return 0,
            };

            if lvl == d - 1 {
                return self.leaf_counts[child as usize] as u64;
            } else {
                curr_node = child as usize;
            }
        }

        // Subtree leaf sum from curr_node
        self.subtree_leaf_sum(curr_node, prefix.len())
    }

    fn subtree_leaf_sum(&self, start_node: usize, start_level: usize) -> u64 {
        let d = self.d();
        let mut total: u64 = 0;
        let mut stack = vec![(start_node, start_level)];

        while let Some((node_idx, lvl)) = stack.pop() {
            let node = &self.nodes[node_idx];
            match node {
                Node::Small { children, .. } => {
                    for &child in children {
                        if lvl == d - 1 {
                            total += self.leaf_counts[child as usize] as u64;
                        } else {
                            stack.push((child as usize, lvl + 1));
                        }
                    }
                }
                Node::Large { map } => {
                    for &child in map.values() {
                        if lvl == d - 1 {
                            total += self.leaf_counts[child as usize] as u64;
                        } else {
                            stack.push((child as usize, lvl + 1));
                        }
                    }
                }
            }
        }

        total
    }

    /// Exact capacity-based memory accounting per LLR-TRIE-006 and AEG-IDX-006.
    #[inline]
    pub fn memory_bytes(&self) -> usize {
        let mut bytes = std::mem::size_of::<Self>();
        bytes += self.level_order.capacity() * std::mem::size_of::<usize>();
        bytes += self.leaf_counts.capacity() * std::mem::size_of::<u32>();
        bytes += self.nodes.capacity() * std::mem::size_of::<Node>();
        bytes += self.node_heap_bytes;

        bytes += self.watermark.storage_version.capacity();
        if let Some(ld) = &self.last_decrement_version {
            bytes += ld.storage_version.capacity();
        }

        if let Some(eb) = &self.entity_bookkeeper {
            bytes += eb.memory_bytes();
        }

        bytes
    }

    /// Enumerate all active equivalence class keys and counts (where count > 0)
    /// in policy order.
    pub fn iter_classes(&self) -> Vec<(ClassKey, u32)> {
        let mut results = Vec::new();
        let d = self.d();
        if d == 0 || self.nodes.is_empty() {
            return results;
        }
        let mut current_levels = vec![0u32; d];
        self.collect_classes(self.root as usize, 0, &mut current_levels, &mut results);
        results
    }

    fn collect_classes(
        &self,
        node_idx: usize,
        lvl: usize,
        current: &mut [u32],
        out: &mut Vec<(ClassKey, u32)>,
    ) {
        let d = self.d();
        if node_idx >= self.nodes.len() {
            return;
        }
        let node = &self.nodes[node_idx];
        match node {
            Node::Small { keys, children } => {
                for (&code, &child) in keys.iter().zip(children.iter()) {
                    current[lvl] = code;
                    if lvl == d - 1 {
                        let leaf_idx = child as usize;
                        if leaf_idx < self.leaf_counts.len() {
                            let cnt = self.leaf_counts[leaf_idx];
                            if cnt > 0 {
                                let mut policy_key = SmallVec::with_capacity(d);
                                policy_key.resize(d, 0);
                                for (l, &qi_idx) in self.level_order.iter().enumerate() {
                                    policy_key[qi_idx] = current[l];
                                }
                                out.push((policy_key, cnt));
                            }
                        }
                    } else {
                        self.collect_classes(child as usize, lvl + 1, current, out);
                    }
                }
            }
            Node::Large { map } => {
                for (&code, &child) in map {
                    current[lvl] = code;
                    if lvl == d - 1 {
                        let leaf_idx = child as usize;
                        if leaf_idx < self.leaf_counts.len() {
                            let cnt = self.leaf_counts[leaf_idx];
                            if cnt > 0 {
                                let mut policy_key = SmallVec::with_capacity(d);
                                policy_key.resize(d, 0);
                                for (l, &qi_idx) in self.level_order.iter().enumerate() {
                                    policy_key[qi_idx] = current[l];
                                }
                                out.push((policy_key, cnt));
                            }
                        }
                    } else {
                        self.collect_classes(child as usize, lvl + 1, current, out);
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use smallvec::smallvec;
    use std::collections::HashMap as StdHashMap;

    #[test]
    fn test_trie_lookup_insert_and_subtract() {
        // 3 QIs, level order [0, 1, 2]
        let mut trie = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);

        let k1: ClassKey = smallvec![1, 2, 3];
        let k2: ClassKey = smallvec![1, 2, 4];
        let k3: ClassKey = smallvec![2, 5, 6];

        assert_eq!(trie.lookup(&k1), 0);
        assert_eq!(trie.classes(), 0);

        trie.insert_or_add(&k1, 5).unwrap();
        assert_eq!(trie.lookup(&k1), 5);
        assert_eq!(trie.classes(), 1);

        trie.insert_or_add(&k2, 3).unwrap();
        assert_eq!(trie.lookup(&k2), 3);
        assert_eq!(trie.classes(), 2);

        // In-place increment
        trie.insert_or_add(&k1, 2).unwrap();
        assert_eq!(trie.lookup(&k1), 7);
        assert_eq!(trie.classes(), 2);

        // Missing key
        assert_eq!(trie.lookup(&k3), 0);

        // Subtract
        assert_eq!(trie.subtract(&k2, 1), 2);
        assert_eq!(trie.lookup(&k2), 2);
        assert_eq!(trie.classes(), 2);

        // Subtract down to 0
        assert_eq!(trie.subtract(&k2, 2), 0);
        assert_eq!(trie.lookup(&k2), 0);
        assert_eq!(trie.classes(), 1);

        // Subtract saturating at 0
        assert_eq!(trie.subtract(&k2, 5), 0);
    }

    #[test]
    fn test_trie_iter_classes_default_and_permuted() {
        // Test default level order [0, 1, 2]
        let mut trie1 = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);
        let k1: ClassKey = smallvec![10, 20, 30];
        let k2: ClassKey = smallvec![10, 20, 40];
        trie1.insert_or_add(&k1, 5).unwrap();
        trie1.insert_or_add(&k2, 8).unwrap();

        let mut classes1 = trie1.iter_classes();
        classes1.sort_by_key(|(k, _)| (k[0], k[1], k[2]));
        assert_eq!(classes1.len(), 2);
        assert_eq!(classes1[0], (k1.clone(), 5));
        assert_eq!(classes1[1], (k2.clone(), 8));

        // Test permuted level order [2, 0, 1]
        let mut trie2 = Trie::new(vec![2, 0, 1], 512 * 1024 * 1024);
        trie2.insert_or_add(&k1, 5).unwrap();
        trie2.insert_or_add(&k2, 8).unwrap();

        let mut classes2 = trie2.iter_classes();
        classes2.sort_by_key(|(k, _)| (k[0], k[1], k[2]));
        assert_eq!(classes2.len(), 2);
        assert_eq!(classes2[0], (k1, 5));
        assert_eq!(classes2[1], (k2, 8));
    }

    #[test]
    fn test_node_small_to_large_transition() {
        // d = 2, fanout test on root node
        let mut trie = Trie::new(vec![0, 1], 512 * 1024 * 1024);

        // Insert 32 distinct keys under root
        for i in 0..32 {
            let key: ClassKey = smallvec![i, 100];
            trie.insert_or_add(&key, 1).unwrap();
        }

        // Verify root node is still Small
        match &trie.nodes[trie.root as usize] {
            Node::Small { keys, .. } => assert_eq!(keys.len(), 32),
            Node::Large { .. } => panic!("Expected Small node at 32 keys"),
        }

        // 33rd key triggers conversion to Large
        let key_33: ClassKey = smallvec![32, 100];
        trie.insert_or_add(&key_33, 1).unwrap();

        match &trie.nodes[trie.root as usize] {
            Node::Large { map } => assert_eq!(map.len(), 33),
            Node::Small { .. } => panic!("Expected Large node at 33 keys"),
        }

        // Verify all 33 lookups still work exactly
        for i in 0..=32 {
            let key: ClassKey = smallvec![i, 100];
            assert_eq!(trie.lookup(&key), 1);
        }
    }

    #[test]
    fn test_prefix_count_traversal() {
        let mut trie = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);

        trie.insert_or_add(&smallvec![10, 20, 1], 4).unwrap();
        trie.insert_or_add(&smallvec![10, 20, 2], 6).unwrap();
        trie.insert_or_add(&smallvec![10, 30, 3], 5).unwrap();
        trie.insert_or_add(&smallvec![40, 50, 6], 10).unwrap();

        // Prefix [10, 20] should sum 4 + 6 = 10
        assert_eq!(trie.prefix_count(&[10, 20]), 10);

        // Prefix [10] should sum 4 + 6 + 5 = 15
        assert_eq!(trie.prefix_count(&[10]), 15);

        // Prefix [40] should sum 10
        assert_eq!(trie.prefix_count(&[40]), 10);

        // Missing prefix
        assert_eq!(trie.prefix_count(&[99]), 0);
    }

    #[test]
    fn test_memory_ceiling_saturation() {
        // Very small ceiling of 1 KB
        let mut trie = Trie::new(vec![0, 1], 1024);

        let k1: ClassKey = smallvec![1, 10];
        assert!(trie.insert_or_add(&k1, 5).is_ok());

        // Existing paths can still be updated!
        assert!(trie.insert_or_add(&k1, 2).is_ok());
        assert_eq!(trie.lookup(&k1), 7);

        // Insert many keys until ceiling is hit
        let mut hit_pressure = false;
        for i in 2..500 {
            let key: ClassKey = smallvec![i, 10];
            if let Err(CoreError::MemoryPressure) = trie.insert_or_add(&key, 1) {
                hit_pressure = true;
                break;
            }
        }

        assert!(hit_pressure);
        assert!(trie.is_saturated());

        // Existing path k1 STILL updates fine under memory pressure!
        assert!(trie.insert_or_add(&k1, 3).is_ok());
        assert_eq!(trie.lookup(&k1), 10);
    }

    #[test]
    fn test_trie_vs_hashmap_equivalence() {
        let mut trie = Trie::new(vec![1, 0, 2], 512 * 1024 * 1024);
        let mut map: StdHashMap<ClassKey, u32> = StdHashMap::new();

        let test_keys: Vec<ClassKey> = vec![
            smallvec![0, 0, 0],
            smallvec![1, 2, 3],
            smallvec![2, 1, 3],
            smallvec![1, 2, 4],
            smallvec![5, 5, 5],
            smallvec![1, 2, 3], // duplicate
            smallvec![10, 20, 30],
        ];

        for (idx, key) in test_keys.iter().enumerate() {
            let delta = (idx as u32) + 1;
            trie.insert_or_add(key, delta).unwrap();
            *map.entry(key.clone()).or_insert(0) += delta;
        }

        assert_eq!(trie.classes(), map.len() as u64);

        for (key, expected_count) in &map {
            assert_eq!(trie.lookup(key), *expected_count);
        }

        // Test non-existent keys
        assert_eq!(trie.lookup(&smallvec![99, 99, 99]), 0);
        assert_eq!(trie.lookup(&smallvec![1, 2, 99]), 0);
    }

    #[test]
    fn test_memory_accounting_accuracy() {
        let mut trie = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);

        for i in 0..500 {
            let key: ClassKey = smallvec![i % 10, i % 25, i];
            trie.insert_or_add(&key, 1).unwrap();
        }

        let accounted = trie.memory_bytes();
        assert!(accounted > 0);

        // Sanity check that memory accounting includes all nodes and leaf counts
        let min_expected = trie.nodes.len() * std::mem::size_of::<Node>()
            + trie.leaf_counts.len() * std::mem::size_of::<u32>();
        assert!(accounted >= min_expected);
    }

    proptest::proptest! {
        #[test]
        fn proptest_trie_vs_hashmap(
            entries in proptest::collection::vec(
                (proptest::collection::vec(0u32..50u32, 3..=3), 1u32..10u32),
                1..100
            )
        ) {
            let mut trie = Trie::new(vec![0, 1, 2], 512 * 1024 * 1024);
            let mut map = StdHashMap::new();

            for (codes, delta) in entries {
                let key: ClassKey = codes.into();
                trie.insert_or_add(&key, delta).unwrap();
                *map.entry(key).or_insert(0) += delta;
            }

            proptest::prop_assert_eq!(trie.classes(), map.len() as u64);
            for (key, count) in &map {
                proptest::prop_assert_eq!(trie.lookup(key), *count);
            }
        }
    }

    #[test]
    fn test_entity_model_scenario_s3() {
        use crate::entity::hash_entity_token;

        // k = 5, level order [0, 1]
        let mut trie = Trie::new_entity(vec![0, 1], 512 * 1024 * 1024);
        assert!(trie.is_entity_model());

        let class_key: ClassKey = smallvec![10, 20];
        let p1 = hash_entity_token("patient_001");

        // S3: One patient token with 5 encounters in a new class
        // Candidate batch evaluation: 5 rows with same entity p1
        let (admitted, hist, new_ents) =
            trie.evaluate_class_entity_admission(&class_key, &[p1, p1, p1, p1, p1], 5);
        assert!(!admitted, "1 distinct entity < k=5, must not be admitted");
        assert_eq!(hist, 0);
        assert_eq!(new_ents, 1);

        // Record the 5 encounters for p1
        let count = trie
            .insert_entity_encounter(&class_key, p1, 5)
            .expect("Insert should succeed");
        assert_eq!(count, 1, "Class must count exactly 1 distinct entity");
        assert_eq!(trie.lookup(&class_key), 1);
        assert_eq!(trie.classes(), 1);

        // Next batch: 4 distinct new patients
        let p2 = hash_entity_token("patient_002");
        let p3 = hash_entity_token("patient_003");
        let p4 = hash_entity_token("patient_004");
        let p5 = hash_entity_token("patient_005");

        let (admitted_2, hist_2, new_ents_2) =
            trie.evaluate_class_entity_admission(&class_key, &[p2, p3, p4, p5], 5);
        assert!(
            admitted_2,
            "1 (hist) + 4 (new) = 5 >= k=5, must be admitted"
        );
        assert_eq!(hist_2, 1);
        assert_eq!(new_ents_2, 4);

        // Apply increments for the 4 patients
        trie.insert_entity_encounters(&class_key, &[(p2, 1), (p3, 2), (p4, 1), (p5, 3)])
            .unwrap();
        assert_eq!(trie.lookup(&class_key), 5);
    }

    #[test]
    fn test_entity_model_migration() {
        use crate::entity::hash_entity_token;

        let mut trie = Trie::new_entity(vec![0, 1], 512 * 1024 * 1024);
        let class_a: ClassKey = smallvec![100, 200];
        let class_b: ClassKey = smallvec![300, 400];
        let p = hash_entity_token("migrating_patient");

        // Initially patient P has 3 rows in class A
        trie.insert_entity_encounter(&class_a, p, 3).unwrap();
        assert_eq!(trie.lookup(&class_a), 1);
        assert_eq!(trie.lookup(&class_b), 0);
        assert_eq!(trie.classes(), 1);

        // Partial delete of 2 rows from class A (1 row remains):
        let c_a_mid = trie.subtract_entity_encounter(&class_a, p, 2);
        assert_eq!(
            c_a_mid, 1,
            "P still has 1 row in class A, distinct count remains 1"
        );
        assert_eq!(trie.lookup(&class_a), 1);

        // Full delete of remaining 1 row from class A:
        let c_a_final = trie.subtract_entity_encounter(&class_a, p, 1);
        assert_eq!(
            c_a_final, 0,
            "P has 0 rows in class A, distinct count drops to 0"
        );
        assert_eq!(trie.lookup(&class_a), 0);
        assert_eq!(trie.classes(), 0);

        // Insert patient P with 3 rows in class B:
        let c_b = trie.insert_entity_encounter(&class_b, p, 3).unwrap();
        assert_eq!(c_b, 1, "P is now in class B, distinct count is 1");
        assert_eq!(trie.lookup(&class_b), 1);
        assert_eq!(trie.classes(), 1);
    }

    #[test]
    fn test_entity_model_short_circuit_and_eval() {
        use crate::entity::hash_entity_token;

        let trie = Trie::new_entity(vec![0], 512 * 1024 * 1024);
        let key: ClassKey = smallvec![42];

        let e1 = hash_entity_token("e1");
        let e2 = hash_entity_token("e2");
        let e3 = hash_entity_token("e3");

        // k = 3, batch has 3 distinct entities -> short circuits!
        let (admitted, hist, new_cnt) =
            trie.evaluate_class_entity_admission(&key, &[e1, e2, e3], 3);
        assert!(admitted);
        assert_eq!(hist, 0);
        assert_eq!(new_cnt, 3);
    }

    #[test]
    fn test_entity_trie_serialization_roundtrip() {
        use crate::entity::hash_entity_token;

        let mut trie = Trie::new_entity(vec![0, 1], 512 * 1024 * 1024);
        let key: ClassKey = smallvec![5, 10];
        let p = hash_entity_token("p_test");
        trie.insert_entity_encounter(&key, p, 2).unwrap();

        // Roundtrip JSON
        let json = serde_json::to_string(&trie).unwrap();
        let trie_json: Trie = serde_json::from_str(&json).unwrap();
        assert_eq!(trie_json.lookup(&key), 1);
        assert!(trie_json.is_entity_model());

        // Roundtrip Bincode
        let bin = bincode::serialize(&trie).unwrap();
        let trie_bin: Trie = bincode::deserialize(&bin).unwrap();
        assert_eq!(trie_bin.lookup(&key), 1);
        assert!(trie_bin.is_entity_model());
    }
}

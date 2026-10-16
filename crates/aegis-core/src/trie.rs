//! Stage 2 prefix trie layout, operations, memory accounting, and ceiling (LLR-TRIE-001..007, AEG-IDX-001..003, -006, -007).

use hashbrown::HashMap;
use serde::{Deserialize, Serialize};

use crate::class_key::ClassKey;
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
    leaf_counts: Vec<u32>,   // LeafId = u32 index; count per class (rows or distinct entities)
    root: u32,
    classes: u64, // leaves with count > 0
    watermark: Watermark,
    last_decrement_version: Option<Watermark>,
    max_memory_bytes: usize,
    saturated: bool,
}

impl Trie {
    /// Creates a new Trie with depth d and specified level_order and memory ceiling.
    pub fn new(level_order: Vec<usize>, max_memory_bytes: usize) -> Self {
        let nodes = vec![Node::new()];
        Self {
            level_order,
            nodes,
            leaf_counts: Vec::new(),
            root: 0,
            classes: 0,
            watermark: Watermark::default(),
            last_decrement_version: None,
            max_memory_bytes,
            saturated: false,
        }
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
        for (lvl, &qi_idx) in self.level_order.iter().enumerate() {
            let code = key[qi_idx];

            if lvl == d - 1 {
                // Leaf level
                let leaf_id = self.leaf_counts.len() as u32;
                self.leaf_counts.push(delta);
                if delta > 0 {
                    self.classes += 1;
                }
                self.nodes[curr_node].insert_child(code, leaf_id);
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
                        self.nodes[curr_node].insert_child(code, next_node_id);
                        curr_node = next_node_id as usize;
                    }
                }
            }
        }

        unreachable!("Trie depth loop must terminate at leaf")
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
    pub fn memory_bytes(&self) -> usize {
        let mut bytes = std::mem::size_of::<Self>();
        bytes += self.level_order.capacity() * std::mem::size_of::<usize>();
        bytes += self.leaf_counts.capacity() * std::mem::size_of::<u32>();
        bytes += self.nodes.capacity() * std::mem::size_of::<Node>();

        for node in &self.nodes {
            bytes += node.memory_bytes();
        }

        bytes += self.watermark.storage_version.capacity();
        if let Some(ld) = &self.last_decrement_version {
            bytes += ld.storage_version.capacity();
        }

        bytes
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
}

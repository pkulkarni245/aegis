//! Packed-key hash map baseline for Stage 2 comparison (LLR-TRIE-008, AEG-IDX-005).

use hashbrown::HashMap;

use crate::class_key::ClassKey;

/// Packed class key representation: either packed into a u128 or boxed slice fallback.
#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub enum PackedKey {
    Packed(u128),
    Unpacked(Box<[u32]>),
}

/// Baseline packed-key HashMap for benchmarking vs the prefix trie.
#[derive(Clone, Debug)]
pub struct HashedBaseline {
    map: HashMap<PackedKey, u32>,
    bit_widths: Vec<u32>,
    can_pack: bool,
}

impl HashedBaseline {
    pub fn new(bit_widths: Vec<u32>) -> Self {
        let total_bits: u32 = bit_widths.iter().sum();
        let can_pack = total_bits <= 128 && !bit_widths.is_empty();
        Self {
            map: HashMap::new(),
            bit_widths,
            can_pack,
        }
    }

    pub fn pack_key(&self, key: &ClassKey) -> PackedKey {
        if self.can_pack && key.len() == self.bit_widths.len() {
            let mut packed: u128 = 0;
            let mut shift: u32 = 0;
            for (&code, &width) in key.iter().zip(self.bit_widths.iter()) {
                packed |= ((code as u128) & ((1u128 << width) - 1)) << shift;
                shift += width;
            }
            PackedKey::Packed(packed)
        } else {
            PackedKey::Unpacked(key.as_slice().into())
        }
    }

    pub fn lookup(&self, key: &ClassKey) -> u32 {
        let packed = self.pack_key(key);
        self.map.get(&packed).copied().unwrap_or(0)
    }

    pub fn insert_or_add(&mut self, key: &ClassKey, delta: u32) -> u32 {
        let packed = self.pack_key(key);
        let entry = self.map.entry(packed).or_insert(0);
        *entry += delta;
        *entry
    }

    pub fn len(&self) -> usize {
        self.map.len()
    }

    pub fn is_empty(&self) -> bool {
        self.map.is_empty()
    }

    pub fn memory_bytes(&self) -> usize {
        std::mem::size_of::<Self>()
            + self.bit_widths.capacity() * std::mem::size_of::<u32>()
            + self.map.capacity() * (std::mem::size_of::<(PackedKey, u32)>() + 1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use smallvec::smallvec;

    #[test]
    fn test_hashed_baseline_packed_and_unpacked() {
        // Can pack: 3 QIs with 16 bits each = 48 bits <= 128
        let mut baseline = HashedBaseline::new(vec![16, 16, 16]);
        let k1: ClassKey = smallvec![10, 20, 30];

        assert_eq!(baseline.lookup(&k1), 0);
        assert_eq!(baseline.insert_or_add(&k1, 5), 5);
        assert_eq!(baseline.lookup(&k1), 5);
        assert_eq!(baseline.insert_or_add(&k1, 3), 8);
        assert_eq!(baseline.lookup(&k1), 8);

        // Cannot pack: sum of widths > 128
        let mut unpacked_baseline = HashedBaseline::new(vec![64, 64, 64]);
        assert_eq!(unpacked_baseline.insert_or_add(&k1, 7), 7);
        assert_eq!(unpacked_baseline.lookup(&k1), 7);
    }
}

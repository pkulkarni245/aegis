//! ENTITY subject model bookkeeping (LLR-ENT-001..005, AEG-IDX-004).

use arrow_array::cast::AsArray;
use arrow_array::ArrayRef;
use hashbrown::HashMap;
use serde::{Deserialize, Deserializer, Serialize, Serializer};
use xxhash_rust::xxh3::xxh3_128;

/// Computes the 128-bit entity ID from UTF-8 token string (LLR-ENT-001).
#[inline]
pub fn hash_entity_token(token: &str) -> u128 {
    xxh3_128(token.as_bytes())
}

/// Computes the 128-bit entity ID from raw token bytes.
#[inline]
pub fn hash_entity_bytes(bytes: &[u8]) -> u128 {
    xxh3_128(bytes)
}

/// Extracts entity token as 128-bit hash from an Arrow array at a given row index.
/// Returns None if the value is null or empty.
pub fn extract_entity_token(array: &ArrayRef, row_idx: usize) -> Option<u128> {
    if array.is_null(row_idx) {
        return None;
    }
    if let Some(str_arr) = array.as_string_opt::<i32>() {
        let s = str_arr.value(row_idx);
        if s.is_empty() {
            None
        } else {
            Some(hash_entity_token(s))
        }
    } else if let Some(str_arr) = array.as_string_opt::<i64>() {
        let s = str_arr.value(row_idx);
        if s.is_empty() {
            None
        } else {
            Some(hash_entity_token(s))
        }
    } else if let Some(int_arr) = array.as_primitive_opt::<arrow_array::types::Int64Type>() {
        let v = int_arr.value(row_idx);
        let s = v.to_string();
        Some(hash_entity_token(&s))
    } else if let Some(int_arr) = array.as_primitive_opt::<arrow_array::types::Int32Type>() {
        let v = int_arr.value(row_idx);
        let s = v.to_string();
        Some(hash_entity_token(&s))
    } else if let Some(uint_arr) = array.as_primitive_opt::<arrow_array::types::UInt64Type>() {
        let v = uint_arr.value(row_idx);
        let s = v.to_string();
        Some(hash_entity_token(&s))
    } else if let Some(uint_arr) = array.as_primitive_opt::<arrow_array::types::UInt32Type>() {
        let v = uint_arr.value(row_idx);
        let s = v.to_string();
        Some(hash_entity_token(&s))
    } else if let Some(bin_arr) = array.as_binary_opt::<i32>() {
        let b = bin_arr.value(row_idx);
        if b.is_empty() {
            None
        } else {
            Some(hash_entity_bytes(b))
        }
    } else if let Some(bin_arr) = array.as_binary_opt::<i64>() {
        let b = bin_arr.value(row_idx);
        if b.is_empty() {
            None
        } else {
            Some(hash_entity_bytes(b))
        }
    } else {
        None
    }
}

/// Bookkeeping table for ENTITY subject model (LLR-ENT-002..004).
/// Maps (entity_id, leaf_id) -> row count for that entity in that class.
#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct EntityBookkeeper {
    pairs: HashMap<(u128, u32), u32>,
}

impl Serialize for EntityBookkeeper {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: Serializer,
    {
        use serde::ser::SerializeSeq;
        let mut seq = serializer.serialize_seq(Some(self.pairs.len()))?;
        for (&(entity_id, leaf_id), &count) in &self.pairs {
            if count > 0 {
                seq.serialize_element(&(entity_id, leaf_id, count))?;
            }
        }
        seq.end()
    }
}

impl<'de> Deserialize<'de> for EntityBookkeeper {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: Deserializer<'de>,
    {
        let entries: Vec<(u128, u32, u32)> = Vec::deserialize(deserializer)?;
        let mut pairs = HashMap::with_capacity(entries.len());
        for (entity_id, leaf_id, count) in entries {
            if count > 0 {
                pairs.insert((entity_id, leaf_id), count);
            }
        }
        Ok(Self { pairs })
    }
}

impl EntityBookkeeper {
    pub fn new() -> Self {
        Self {
            pairs: HashMap::new(),
        }
    }

    /// Checks whether an entity already has at least one row in the given leaf class.
    #[inline]
    pub fn has_entity(&self, entity_id: u128, leaf_id: u32) -> bool {
        self.pairs.get(&(entity_id, leaf_id)).copied().unwrap_or(0) > 0
    }

    /// Returns the current row count for an entity in the given leaf class.
    #[inline]
    pub fn entity_row_count(&self, entity_id: u128, leaf_id: u32) -> u32 {
        self.pairs.get(&(entity_id, leaf_id)).copied().unwrap_or(0)
    }

    /// Records the insert of rows for an entity in a class (LLR-ENT-003).
    /// Returns true if this is the first row for this entity in this class (i.e. went from 0 to >0),
    /// which indicates that the leaf distinct-entity count should be incremented.
    pub fn record_insert(&mut self, entity_id: u128, leaf_id: u32, row_count: u32) -> bool {
        if row_count == 0 {
            return false;
        }
        let entry = self.pairs.entry((entity_id, leaf_id)).or_insert(0);
        let was_zero = *entry == 0;
        *entry += row_count;
        was_zero
    }

    /// Records the deletion of rows for an entity in a class.
    /// Returns true if the entity's row count in this class reached 0 (i.e. went from >0 to 0),
    /// which indicates that the leaf distinct-entity count should be decremented.
    pub fn record_delete(&mut self, entity_id: u128, leaf_id: u32, row_count: u32) -> bool {
        if row_count == 0 {
            return false;
        }
        if let Some(entry) = self.pairs.get_mut(&(entity_id, leaf_id)) {
            let was_positive = *entry > 0;
            *entry = entry.saturating_sub(row_count);
            was_positive && *entry == 0
        } else {
            false
        }
    }

    /// Iterator over active (entity_id, leaf_id, count) pairs.
    pub fn iter(&self) -> impl Iterator<Item = ((u128, u32), u32)> + '_ {
        self.pairs.iter().map(|(&k, &v)| (k, v))
    }

    /// Number of active pairs in the table.
    #[inline]
    pub fn len(&self) -> usize {
        self.pairs.len()
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.pairs.is_empty()
    }

    /// Capacity-based memory size of the entity bookkeeping table in bytes.
    #[inline]
    pub fn memory_bytes(&self) -> usize {
        std::mem::size_of::<Self>()
            + self.pairs.capacity() * (std::mem::size_of::<((u128, u32), u32)>() + 1)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_hash_entity_token_determinism() {
        let t1 = hash_entity_token("patient_123");
        let t2 = hash_entity_token("patient_123");
        let t3 = hash_entity_token("patient_456");

        assert_eq!(t1, t2);
        assert_ne!(t1, t3);
    }

    #[test]
    fn test_record_insert_and_delete() {
        let mut eb = EntityBookkeeper::new();
        let e1 = hash_entity_token("patient_A");
        let leaf_1 = 10;

        assert!(!eb.has_entity(e1, leaf_1));

        // First insert of 3 rows: returns true (went from 0 to 3)
        assert!(eb.record_insert(e1, leaf_1, 3));
        assert!(eb.has_entity(e1, leaf_1));
        assert_eq!(eb.entity_row_count(e1, leaf_1), 3);

        // Second insert of 2 rows for same entity: returns false (already present)
        assert!(!eb.record_insert(e1, leaf_1, 2));
        assert_eq!(eb.entity_row_count(e1, leaf_1), 5);

        // Delete 2 rows: returns false (3 rows remain)
        assert!(!eb.record_delete(e1, leaf_1, 2));
        assert_eq!(eb.entity_row_count(e1, leaf_1), 3);
        assert!(eb.has_entity(e1, leaf_1));

        // Delete remaining 3 rows: returns true (reached 0)
        assert!(eb.record_delete(e1, leaf_1, 3));
        assert_eq!(eb.entity_row_count(e1, leaf_1), 0);
        assert!(!eb.has_entity(e1, leaf_1));
    }

    #[test]
    fn test_entity_bookkeeper_serialization() {
        let mut eb = EntityBookkeeper::new();
        let e1 = hash_entity_token("patient_1");
        let e2 = hash_entity_token("patient_2");
        eb.record_insert(e1, 1, 5);
        eb.record_insert(e2, 2, 3);

        // JSON serialization
        let json = serde_json::to_string(&eb).unwrap();
        let eb_json: EntityBookkeeper = serde_json::from_str(&json).unwrap();
        assert_eq!(eb, eb_json);

        // Bincode serialization
        let bin = bincode::serialize(&eb).unwrap();
        let eb_bin: EntityBookkeeper = bincode::deserialize(&bin).unwrap();
        assert_eq!(eb, eb_bin);
    }
}

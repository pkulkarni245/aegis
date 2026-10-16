//! Categorical dictionary and provisional coding (LLR-DICT-001..003, AEG-NRM-007, -008).

use hashbrown::HashMap;
use serde::{Deserialize, Serialize};

use crate::value::Value;

/// Base value for batch-local provisional codes.
/// Any code with bit 31 set is provisional and must never enter the trie.
pub const PROVISIONAL_CODE_BASE: u32 = 0x8000_0000;

/// Returns true if the code is a batch-local provisional code.
#[inline]
pub fn is_provisional(code: u32) -> bool {
    (code & PROVISIONAL_CODE_BASE) != 0
}

/// A categorical dictionary mapping `Value` to compact `u32` codes (LLR-DICT-001).
/// Code 0 is always reserved for `Value::Null` in every dictionary.
/// Codes are assigned in insertion order and never reused or reassigned while the trie lives.
#[derive(Clone, Debug, PartialEq)]
pub struct Dictionary {
    map: HashMap<Value, u32>,
    values: Vec<Value>,
}

impl Serialize for Dictionary {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: serde::Serializer,
    {
        self.values.serialize(serializer)
    }
}

impl<'de> Deserialize<'de> for Dictionary {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        let values: Vec<Value> = Vec::deserialize(deserializer)?;
        let mut map = HashMap::with_capacity(values.len());
        for (idx, val) in values.iter().enumerate() {
            map.insert(val.clone(), idx as u32);
        }
        Ok(Self { map, values })
    }
}

impl Default for Dictionary {
    fn default() -> Self {
        Self::new()
    }
}

impl Dictionary {
    /// Creates a new Dictionary with Code 0 reserved for Value::Null (LLR-DICT-001).
    pub fn new() -> Self {
        let mut map = HashMap::new();
        let values = vec![Value::Null];
        map.insert(Value::Null, 0);
        Self { map, values }
    }

    /// Gets an existing permanent code for a Value if present.
    #[inline]
    pub fn get_code(&self, val: &Value) -> Option<u32> {
        self.map.get(val).copied()
    }

    /// Inserts a value if not present, assigning the next sequential code in insertion order.
    pub fn get_or_insert(&mut self, val: &Value) -> u32 {
        if let Some(&code) = self.map.get(val) {
            code
        } else {
            let code = self.values.len() as u32;
            assert!(
                code < PROVISIONAL_CODE_BASE,
                "Dictionary size exceeded maximum permanent capacity"
            );
            self.values.push(val.clone());
            self.map.insert(val.clone(), code);
            code
        }
    }

    /// Looks up the Value corresponding to a permanent code.
    #[inline]
    pub fn get_value(&self, code: u32) -> Option<&Value> {
        if is_provisional(code) {
            None
        } else {
            self.values.get(code as usize)
        }
    }

    /// Returns the number of distinct values in the dictionary (including Null at 0).
    #[inline]
    pub fn len(&self) -> usize {
        self.values.len()
    }

    /// Returns true if empty (though new() always contains Null, so never empty).
    #[inline]
    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }

    /// Read-only slice of values in insertion code order.
    #[inline]
    pub fn values(&self) -> &[Value] {
        &self.values
    }
}

/// Batch-local provisional dictionary for out-of-vocabulary values during evaluation.
/// Provisional codes start at 0x8000_0000 and are unique per distinct value within the batch (LLR-DICT-002).
#[derive(Clone, Debug, Default)]
pub struct BatchProvisionalDict {
    map: HashMap<Value, u32>,
    values: Vec<Value>,
    next_code: u32,
}

impl BatchProvisionalDict {
    pub fn new() -> Self {
        Self {
            map: HashMap::new(),
            values: Vec::new(),
            next_code: PROVISIONAL_CODE_BASE,
        }
    }

    /// Looks up or assigns a provisional code starting at 0x8000_0000.
    pub fn get_or_create(&mut self, val: &Value) -> u32 {
        if let Some(&code) = self.map.get(val) {
            code
        } else {
            let code = self.next_code;
            self.next_code += 1;
            self.values.push(val.clone());
            self.map.insert(val.clone(), code);
            code
        }
    }

    /// Looks up value for a provisional code.
    pub fn get_value(&self, code: u32) -> Option<&Value> {
        if !is_provisional(code) {
            return None;
        }
        let idx = (code - PROVISIONAL_CODE_BASE) as usize;
        self.values.get(idx)
    }

    /// Number of novel values in this batch.
    pub fn len(&self) -> usize {
        self.values.len()
    }

    pub fn is_empty(&self) -> bool {
        self.values.is_empty()
    }

    /// Returns the novel values in assigned provisional code order.
    pub fn values(&self) -> &[Value] {
        &self.values
    }
}

/// Remaps a provisional code from a batch provisional dictionary to a permanent code in the main dictionary (LLR-DICT-003).
/// If the code is already permanent, it is returned unchanged.
pub fn remap_code(code: u32, batch_dict: &BatchProvisionalDict, main_dict: &mut Dictionary) -> u32 {
    if !is_provisional(code) {
        code
    } else {
        let val = batch_dict
            .get_value(code)
            .expect("Provisional code must exist in batch provisional dictionary");
        main_dict.get_or_insert(val)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_code_0_reserved_for_null() {
        let dict = Dictionary::new();
        assert_eq!(dict.len(), 1);
        assert_eq!(dict.get_code(&Value::Null), Some(0));
        assert_eq!(dict.get_value(0), Some(&Value::Null));
    }

    #[test]
    fn test_dictionary_sequential_codes() {
        let mut dict = Dictionary::new();
        let code_a = dict.get_or_insert(&Value::str("apple"));
        let code_b = dict.get_or_insert(&Value::str("banana"));
        let code_a2 = dict.get_or_insert(&Value::str("apple"));

        assert_eq!(code_a, 1);
        assert_eq!(code_b, 2);
        assert_eq!(code_a2, 1);
        assert_eq!(dict.len(), 3);

        assert_eq!(dict.get_value(1), Some(&Value::str("apple")));
        assert_eq!(dict.get_value(2), Some(&Value::str("banana")));
        assert_eq!(dict.get_value(3), None);
    }

    #[test]
    fn test_provisional_codes_and_remapping() {
        let mut dict = Dictionary::new();
        let _ = dict.get_or_insert(&Value::str("existing"));

        let mut batch_dict = BatchProvisionalDict::new();
        // S2: falconer x2 and astronaut x3
        let falconer_1 = batch_dict.get_or_create(&Value::str("falconer"));
        let falconer_2 = batch_dict.get_or_create(&Value::str("falconer"));
        let astronaut = batch_dict.get_or_create(&Value::str("astronaut"));

        assert_eq!(falconer_1, PROVISIONAL_CODE_BASE);
        assert_eq!(falconer_2, PROVISIONAL_CODE_BASE);
        assert_eq!(astronaut, PROVISIONAL_CODE_BASE + 1);

        assert!(is_provisional(falconer_1));
        assert!(is_provisional(astronaut));
        assert!(!is_provisional(1)); // permanent code for "existing"

        // Distinct novel values get distinct provisional codes (AEG-NRM-008)
        assert_ne!(falconer_1, astronaut);

        // Remap to permanent on apply (Step I)
        let perm_falconer = remap_code(falconer_1, &batch_dict, &mut dict);
        let perm_astronaut = remap_code(astronaut, &batch_dict, &mut dict);

        assert_eq!(perm_falconer, 2);
        assert_eq!(perm_astronaut, 3);
        assert!(!is_provisional(perm_falconer));
        assert!(!is_provisional(perm_astronaut));
    }

    #[test]
    fn test_dictionary_serialization_stability() {
        let mut dict = Dictionary::new();
        dict.get_or_insert(&Value::Int(42));
        dict.get_or_insert(&Value::str("boston"));

        let serialized = serde_json::to_string(&dict).unwrap();
        let deserialized: Dictionary = serde_json::from_str(&serialized).unwrap();

        assert_eq!(dict, deserialized);
        assert_eq!(deserialized.get_code(&Value::Null), Some(0));
        assert_eq!(deserialized.get_code(&Value::Int(42)), Some(1));
        assert_eq!(deserialized.get_code(&Value::str("boston")), Some(2));
    }
}

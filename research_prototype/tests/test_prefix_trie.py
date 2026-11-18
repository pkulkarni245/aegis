import pytest
from app.prefix_trie import DeterministicPrefixTrie

def test_prefix_trie_insert_and_contains():
    trie = DeterministicPrefixTrie()
    
    # basic insert
    trie.insert((10, 20, 30))
    trie.insert((10, 25, 40))
    trie.insert((15, 20, 30))
    
    # exact matches
    assert trie.contains((10, 20, 30)) is True
    assert trie.contains((10, 25, 40)) is True
    assert trie.contains((15, 20, 30)) is True
    
    # novel cartesian spoofs (partial matches but not full)
    assert trie.contains((10, 20, 40)) is False
    assert trie.contains((15, 25, 30)) is False
    assert trie.contains((99, 99, 99)) is False

def test_prefix_trie_prefix_sharing_compression():
    trie = DeterministicPrefixTrie()
    
    # many rows sharing common prefix
    for i in range(100):
        trie.insert((1, 2, i))
        
    # root + val1 + val2 + 100 leaves
    assert trie.total_paths == 100
    assert trie.total_nodes < 110 # heavy prefix deduplication
    assert trie.memory_footprint_estimate() > 0

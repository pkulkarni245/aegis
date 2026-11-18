#!/usr/bin/env bash
#
# run_milestone3_spatial_trie_evaluation.sh
# orchestrates unit tests and cross-dataset benchmarks for the hybrid spatial-trie engine
#

set -eo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "=== Milestone 3: Hybrid Spatial-Trie Zero-IO Evaluation ==="
echo "Repo dir: $REPO_DIR"
echo "Timestamp: $(date '+%Y-%m-%d %H:%M:%S')"

# 1. run unit tests
echo -e "\n[1/3] Running unit tests for Prefix Trie and Hybrid Spatial-Trie Engine..."
PYTHONPATH=. pytest tests/test_prefix_trie.py tests/test_hybrid_spatial_trie.py -v --tb=short

# 2. full regression pass
echo -e "\n[2/3] Running full regression test suite..."
PYTHONPATH=. pytest tests/ -q

# 3. cross dataset benchmark across 3 archetypes
echo -e "\n[3/3] Running cross-dataset benchmark across Demographic, Healthcare, and Financial archetypes..."
PYTHONPATH=. python3 scripts/benchmark_cross_dataset_spatial_trie.py

echo -e "\n=== Milestone 3 Evaluation Complete ==="
echo "Results written to: $REPO_DIR/spatial_trie_cross_dataset_results.json"

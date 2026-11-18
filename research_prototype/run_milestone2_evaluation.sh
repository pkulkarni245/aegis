#!/usr/bin/env bash
#
# run_milestone2_evaluation.sh
# Orchestrates test verification and cross-dataset benchmarks for Milestone 2.
#

set -eo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_DIR"

echo "=== Milestone 2: Z-Order Privacy Gating Verification & Benchmark ==="
echo "Working directory: $REPO_DIR"
echo "Timestamp: $(date '+%Y-%m-%d %H:%M:%S')"

# 1. verify dependencies
echo -e "\n[1/3] Checking environment dependencies..."
python3 -c "import pyarrow, deltalake, pandas, numpy, fastapi; print('Dependencies verified successfully.')"

# 2. run unit test suite
echo -e "\n[2/3] Running unit tests for privacy engine and table adapters..."
PYTHONPATH=. pytest tests/test_zorder_privacy_engine.py tests/test_table_adapters.py -v --tb=short

# run regression tests for existing modules
echo -e "\nRunning regression suite to verify zero regressions..."
PYTHONPATH=. pytest tests/test_advanced_compliance.py tests/test_drift_algorithm.py tests/test_manifest_parser.py tests/test_puffin_parser.py -q

# 3. run cross-dataset benchmark across 3 archetypes
echo -e "\n[3/3] Running cross-dataset empirical benchmark across 3 archetypes..."
PYTHONPATH=. python3 scripts/benchmark_cross_dataset.py

echo -e "\n=== Milestone 2 Evaluation Complete ==="
echo "Results written to: $REPO_DIR/benchmark_results_milestone2.json"

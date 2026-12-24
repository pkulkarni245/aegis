# Aegis

Aegis is a real-time admission gate and continuous $k$-anonymity enforcement engine designed to eliminate privacy drift in data lakehouses, analytics warehouses, and streaming event pipelines.

Operating inline before data storage, Aegis evaluates incoming Apache Arrow record batches against approved privacy policies. Records that satisfy $k$-anonymity are committed to storage; sub-$k$ cohorts are held in an isolated quarantine store until sibling records arrive to satisfy $k$, at which point background reconciliation safely releases them into the protected table.

---

## Architecture

Aegis employs a tiered dual-index mechanism:
- **Stage 1 (Spatial Void Gate)**: Multi-dimensional interval index based on Morton Z-order space-filling curves and storage statistics. Proves absence of matching records in history ($c_{\text{hist}} = 0$) with zero historical data reads.
- **Stage 2 (Prefix Trie Index)**: Memory-compact in-memory prefix trie maintaining exact equivalence class frequencies for rapid sub-millisecond evaluation.
- **Quarantine and Asynchronous Reconciler**: Background reconciler thread monitoring quarantined cohorts and releasing them to protected storage once class counts reach $k$.
- **Emergency Spool**: Authenticated AES-256-GCM encrypted spooling for fail-closed handling during storage outages, back-pressure, or degraded mode operation.

Detailed technical architecture is documented in [docs/architecture.md](docs/architecture.md). The security model and threat analysis are in [docs/threat-model.md](docs/threat-model.md). Operational procedures and caller contracts are in [docs/operations.md](docs/operations.md). Vault cryptography (`_aegis_raw_vault`) is specified in [docs/cryptography-and-vault.md](docs/cryptography-and-vault.md), policy epochs & dual-mode migrations in [docs/policy-epochs-and-migration.md](docs/policy-epochs-and-migration.md), and the error catalog in [docs/error-codes.md](docs/error-codes.md).

---

## Quick Start

### 1. Install from PyPI or Build from Source

```bash
# Install prebuilt wheel from PyPI (imports as `import aegis`, CLI is `aegis`)
pip install aegis-privacy-gate

# Optional extras: Cloud KMS envelope providers & native Apache Iceberg
pip install "aegis-privacy-gate[aws,gcp,iceberg]"
```

Or build from source (requires Rust 1.75+ and Python 3.10+):

```bash
# Clone and enter repository
git clone https://github.com/pkulkarni245/aegis.git
cd aegis

# Create virtual environment and install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Compile Rust core and install Python bindings
maturin develop --release
```

### 2. Run the Streaming Example

Execute the end-to-end DuckDB streaming ingestion demonstration:

```bash
python examples/duckdb_streaming_gate.py
```

### 3. Basic Python SDK Usage

```python
import pyarrow as pa
from aegis.adapters.duckdb import DuckDBAdapter
from aegis.gate import AegisGate
from aegis.models import BatchVerdict
from aegis.policy import Policy

# Define schema and privacy policy (k = 5)
schema = pa.schema(
    [
        ("patient_token", pa.string()),
        ("age", pa.int64()),
        ("zipcode", pa.string()),
        ("diagnosis", pa.string()),
    ]
)

policy = Policy.load(
    {
        "policy_version": "1.0.0",
        "status": "approved",
        "mode": "ENFORCE",
        "enforcement": {
            "approved_by": "steward@hospital.org",
            "approved_at": "2026-10-15T00:00:00Z",
            "strict_enforcement": True,
        },
        "k": 5,
        "subject_model": "EVENT",
        "integration_mode": "SDK",
        "table": {"adapter": "duckdb", "name": "patients"},
        "identifiers": [{"column": "patient_token", "form": "KEYED_TOKEN"}],
        "quasi_identifiers": [
            {"column": "age", "type": "integer"},
            {"column": "zipcode", "type": "string"},
        ],
        "sensitive_columns": ["diagnosis"],
        "operational_columns": [],
        "stage1": {"enabled": True, "cliques": [["age"]]},
        "event_attestation": {
            "attested_by": "ingestion_lead",
            "attested_at": "2026-10-15T00:00:00Z",
            "reason": "Quick-start example",
        },
    }
)

# Initialize storage adapter and gate
adapter = DuckDBAdapter("analytics.duckdb", "patients", initial_schema=schema)
adapter.prepare()

gate = AegisGate(
    policy,
    adapter,
    state_dir="aegis_state",  # use durable, non-/tmp paths in production
    spool_dir="aegis_spool",
    spool_key=b"0" * 32,  # demo key only; load a real 32-byte key from your KMS
)

with gate:
    # Five rows share a class (admitted); one row is unique (quarantined)
    batch = pa.RecordBatch.from_pydict(
        {
            "patient_token": [f"tok_{i}" for i in range(6)],
            "age": [35, 35, 35, 35, 35, 88],
            "zipcode": ["02139"] * 5 + ["02138"],
            "diagnosis": ["J45"] * 5 + ["I49.9"],
        },
        schema=schema,
    )
    result = gate.admit(batch, batch_id="batch_20261016_001")

    if result.verdict == BatchVerdict.APPROVED:
        print(f"Admitted all {result.admitted_count} rows.")
    else:
        # PARTIAL / QUARANTINED / SPOOLED
        print(
            f"{result.verdict.value}: admitted {result.admitted_count}, "
            f"quarantined {result.quarantined_count}."
        )
```

### 4. Operational CLI Commands

```bash
# Profile an existing dataset to propose policy quasi-identifiers and cliques
aegis profile --source parquet --path /data/patients/ --output policy.json

# Initialize a table baseline and stage 1 bounds
aegis init --policy policy.json --state-dir /var/lib/aegis/state

# Inspect active gate state, memory usage, and quarantine metrics
aegis inspect --state-dir /var/lib/aegis/state --json

# Drain emergency spool after resolving downstream storage outages
aegis spool drain --policy policy.json --state-dir /var/lib/aegis/state

# Verify index consistency against durable storage
aegis verify-index --policy policy.json --state-dir /var/lib/aegis/state

# Inspect strictly k-suppressed quarantine & dwell telemetry
aegis inspect --policy policy.json --state-dir /var/lib/aegis/state --aggregates --authorized --json

# Check policy transition mode and execute dual-mode migration
aegis policy check-transition --old policy_v1.json --new policy_v2.json --json
aegis policy migrate --from policy_v1.json --to policy_v2.json --state-dir /var/lib/aegis/state
```

---

## Verification

To run the complete test suite:

```bash
# Rust test suite and linter
cargo fmt --all -- --check
cargo clippy --workspace --all-targets -- -D warnings
cargo test --workspace

# Python linter and type checker
ruff check python tests examples
ruff format --check python tests examples
mypy --strict python/aegis

# Pytest functional and scenario suite
pytest tests/
```

## Production Services & Containerized Deployment

Aegis provides a containerized microservice stack ([`docker-compose.yml`](docker-compose.yml)) demonstrating:
1. **Iceberg REST Catalog Proxy Gateway** (`aegis proxy serve` on port `8181`): Evaluates table commit manifests and incoming Parquet data files inline, blocking sub-$k$ commits with HTTP 400.
2. **Mode M5 Operational Monitoring & Prometheus Exporter** (`aegis monitor` on port `9102`): Non-invasive shadow-mode profiling emitting real-time Prometheus telemetry.
3. **Continuous Background Quarantine Reconciler** (`aegis quarantine drain`): Periodically releases quarantined records as sibling arrivals satisfy $k$-anonymity.

To launch the stack:
```bash
docker-compose up -d
```

To run the automated end-to-end services demonstration:
```bash
python examples/production_services_demo.py
```

---

## Enterprise Control Plane (`Aegis Steward`)

For organizations operating multiple downstream SQL, dbt, BI, and ML consumers over Aegis-protected tables, **[Aegis Steward](https://github.com/pkulkarni245/aegis-steward)** provides an optional zero-PII governance and policy-tuning add-on:
- **Zero-Write Day-1 Exposure Audits** (`steward-runner day1-scan`, Apache-2.0) across DuckDB, Parquet, Delta Lake, and Apache Iceberg.
- **Automated Utility Contract Lineage** (`sqlglot` multi-dialect SQL/dbt AST extraction, ML model cards, and span-verified clinical/IRB protocols).
- **Pareto Policy Tuning Studio** simulating zero-I/O trie coarsening and `_aegis_raw_vault` boundary shifts against attested downstream SLAs.
- **Zero-Custody Dual-Signature Approvals & Compliance Bundles** (Ed25519 quorum, SHADOW canaries, epoch cutovers, and signed PDF/ZIP HIPAA §164.514(b) & GDPR Art. 35 Evidence Packs).

---

## License

MIT (c) 2026 [Pavan Kulkarni](https://pavankulkarni.com/?utm_campaign=ghaegiscodelicense)

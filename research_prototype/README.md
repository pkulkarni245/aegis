# Apache Iceberg Inline Privacy Drift Interceptor (PoC)

An inline, $O(1)$-time Privacy Drift Interceptor targeting the **Apache Iceberg REST Catalog specification**. 

This system calculates N-dimensional $k$-anonymity drift in constant time ($O(1)$ with respect to dataset size) during table commits by parsing Iceberg manifest Minimum Bounding Rectangles (MBRs) and Puffin statistics (DataSketches Theta sketches) and applying Maximum Entropy (MaxEnt) estimation—**entirely bypassing Spark data scans**.

---

## 1. Architectural Overview

```
+-----------------------------------------------------------------------------------+
|                                  SPARK CLIENT / ENGINE                             |
|  (PySpark seed_data.py / queries / writes configured with catalog URI)            |
+-----------------------------------------------------------------------------------+
                                       |
                                       | Iceberg REST Protocol (HTTP)
                                       v
+-----------------------------------------------------------------------------------+
|               CATALOG INTERCEPTOR GATEWAY (FastAPI on port 8181)                  |
|                                                                                   |
|  * GET /v1/*, POST /v1/namespaces, etc. ----> Forward directly to Backend Catalog  |
|                                                                                   |
|  * POST /v1/.../tables/... (CommitTableRequest)                                    |
|    1. Intercept payload (JSON) containing snapshot & manifest file pointers       |
|    2. Fetch Avro Manifests / Puffin Stats files from S3/MinIO (or local storage)  |
|    3. Extract Quasi-Identifier Column Bounds (lower_bounds, upper_bounds) & NDVs  |
|    4. Call DriftAlgorithm.estimate_density(bounds, ndvs, record_count)            |
|    5. If k_est >= k_threshold (default k=5.0):                                    |
|         -> Forward CommitTableRequest to backend REST Catalog (port 8182)         |
|         -> Return Catalog's HTTP response (200 OK / 204 No Content)               |
|       If k_est < k_threshold:                                                     |
|         -> BLOCK COMMIT: Return HTTP 400 Bad Request                              |
|            { "error": { "message": "...", "type": "...", "code": 400 } }          |
|            (NEVER return 409 Conflict to prevent OCC infinite retry loops!)       |
+-----------------------------------------------------------------------------------+
                     |                                       |
       Reads Data    | (Manifests, Puffin)     Forward Valid | Commits
                     v                                       v
+-----------------------------+        +--------------------------------------------+
|        OBJECT STORE         |        |         BACKEND ICEBERG REST CATALOG        |
|  MinIO (S3-compatible, 9000)|        |  (tabulario/iceberg-rest container, 8182)  |
|  Stores Data, Manifests,    |        +--------------------------------------------+
|  Puffin Stats               |
+-----------------------------+
```

---

## 2. The Mathematical Primitive: MaxEnt Mondrian Estimator

Traditional $k$-anonymity enforcement requires full $O(N)$ data scans or distributed group-by aggregations across entire partitions, which is unfeasible at commit time on large lakehouses ($10^6 - 10^9$ records).

### Mathematical Formulation
Given $N$ newly appended records and $d$ quasi-identifier dimensions $\mathcal{Q} = \{q_1, q_2, \dots, q_d\}$:

1. **MBR Extraction**: For each dimension $q_i \in \mathcal{Q}$, extract global lower bound $L_i$ and upper bound $U_i$ from the Iceberg manifest metadata.
2. **1D Range Span**:
   $$R_i = \max(U_i - L_i + 1, 1.0)$$
3. **NDV Extraction**: From Apache DataSketches Theta sketch blobs within Puffin statistics (or bounded by range span):
   $$\text{NDV}_i = \min(\text{ThetaSketchNDV}(q_i), R_i)$$
4. **N-Dimensional Bounding Hyper-Volume**:
   $$V = \prod_{i=1}^d R_i$$
5. **Joint Discrete State Capacity**: Under the Principle of Maximum Entropy (MaxEnt), assuming uniform distribution over independent quasi-identifier marginals:
   $$M = \min\left(V, \prod_{i=1}^d \text{NDV}_i\right)$$
6. **Expected Equivalence Class Density ($k_{est}$)**:
   $$k_{est} = \frac{N}{M} = \frac{N}{\min\left(\prod_{i=1}^d R_i, \prod_{i=1}^d \text{NDV}_i\right)}$$

### Computational Complexity
- **Time Complexity**: $O(|\text{manifest entries}| + d) \approx O(1)$ with respect to row count $N$.
- Evaluates commits of millions of rows in sub-millisecond execution time.

---

## 3. Protocol-Level Enforcement & OCC Prevention

### Decision Rule
- Set privacy threshold $k = 5.0$ (configurable via `PRIVACY_K_THRESHOLD`).
- **If $k_{est} \ge 5.0$**: The commit preserves sufficient anonymity density. The gateway proxies the commit payload to the Iceberg REST backend and returns `HTTP 200 OK`.
- **If $k_{est} < 5.0$**: The commit causes privacy drift / degradation. The gateway **explicitly blocks** the commit and returns **`HTTP 400 Bad Request`** with a structured `IcebergErrorResponse`.

### Critical Protocol Rule: Why HTTP 400 and NOT HTTP 409
> [!IMPORTANT]
> **Do NOT return HTTP 409 Conflict.**
> In the Apache Iceberg REST specification, an `HTTP 409 Conflict` indicates an Optimistic Concurrency Control (OCC) conflict (e.g., snapshot collision). When a Spark or PyIceberg client receives a 409, it assumes a transient concurrent commit, reloads table metadata, and retries the commit.
> Returning `HTTP 409` on a deterministic privacy violation causes the client to enter an **infinite retry loop**.
> 
> In contrast, `HTTP 400 Bad Request` signals an unrecoverable semantic validation error, immediately aborting the client transaction and reporting the privacy violation cleanly.

---

## 4. Repository Structure

```
privacy_drift/
├── docker-compose.yml              # Multi-container local Lakehouse stack
├── Dockerfile.interceptor          # FastAPI Gateway image
├── Dockerfile.spark                # PySpark 3.5 + Iceberg runtime image
├── requirements.txt                # Interceptor & algorithm dependencies
├── requirements-spark.txt          # Spark container dependencies
├── app/
│   ├── __init__.py
│   ├── catalog_interceptor.py      # FastAPI REST Catalog Proxy & Interceptor
│   ├── drift_algorithm.py          # MaxEnt Mondrian Estimator (Core Math)
│   ├── manifest_parser.py          # Iceberg Manifest List & Manifest Avro Parser
│   ├── puffin_parser.py            # Puffin Parser & DataSketches Theta Sketch Deserializer
│   └── s3_storage.py               # S3/MinIO & Local URI Storage Reader
├── scripts/
│   ├── adult_census_downloader.py  # UCI Adult Census downloader & generator
│   ├── seed_data.py                # PySpark seeder configuring quasi-identifiers & Puffin
│   └── test_drift_scenarios.py     # End-to-end scenario validator (Scenario A & B)
└── tests/
    ├── test_drift_algorithm.py     # Unit tests for MaxEnt Mondrian Estimator
    ├── test_manifest_parser.py     # Unit tests for Avro manifest & bounds decoding
    ├── test_puffin_parser.py       # Unit tests for Puffin format & Theta sketches
    ├── test_catalog_interceptor.py # Integration tests for FastAPI Interceptor
    └── test_end_to_end.py          # End-to-end commit validation suite
```

---

## 5. Step-by-Step Instructions

### Step 1: Boot the Docker Network
Launch the local Lakehouse environment (MinIO, Iceberg REST, Interceptor Gateway, and Spark):

```bash
docker compose up -d --build
```

Verify that all services are healthy:
```bash
# Check Interceptor health
curl -s http://localhost:8181/health | jq .
```

### Step 2: Seed the Adult Census Table
Execute `seed_data.py` inside the Spark container to download the Adult Census dataset, configure quasi-identifiers (`age`, `hours_per_week`), and write the baseline table:

```bash
docker exec -it spark-iceberg python3 /workspace/scripts/seed_data.py
```

### Step 3: Trigger the Scenario Intercept Tests
Run `test_drift_scenarios.py` to trigger both passing and violating commit transactions:

```bash
docker exec -it spark-iceberg python3 /workspace/scripts/test_drift_scenarios.py
```

**Observed Output:**
- **Scenario A (Dense high-$k$ batch)**:
  - 2,000 records clustered in age $[30, 34]$, hours $[40, 42]$.
  - $k_{est} = \frac{2000}{5 \times 3} = 133.3 \ge 5.0 \implies$ **APPROVED (HTTP 200)**.
- **Scenario B (Sparse outlier batch)**:
  - 10 outlier records scattered across age $[18, 90]$, hours $[5, 95]$.
  - $k_{est} = \frac{10}{73 \times 91} \approx 0.0015 < 5.0 \implies$ **BLOCKED with HTTP 400 Bad Request** (`PrivacyDriftViolationException`).

### Step 4: Run the Full Test Suite
You can also run the complete automated test suite with `pytest`:

```bash
python3 -m pytest tests/ -v
```

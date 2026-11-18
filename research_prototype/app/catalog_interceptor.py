"""
catalog_interceptor.py
======================
FastAPI API Gateway and Inline Privacy Drift Interceptor for Apache Iceberg REST Catalog.

Intercepts CommitTableRequest payloads, inspects manifest MBR bounds and Puffin Theta sketches,
evaluates MaxEnt Mondrian k-anonymity density in O(1) time, and enforces protocol-level
commit blocking (HTTP 400 Bad Request on violation; NEVER HTTP 409 Conflict).
"""

import os
import json
import logging
from typing import Dict, List, Optional, Any, Tuple
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response, HTTPException, status
from fastapi.responses import JSONResponse

from app.drift_algorithm import MaxEntMondrianEstimator, DriftEvaluationResult, ColumnBounds
from app.manifest_parser import ManifestParser
from app.puffin_parser import PuffinParser
from app.s3_storage import StorageReader


# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [PrivacyDriftInterceptor] %(message)s"
)
logger = logging.getLogger("PrivacyDriftInterceptor")

# Configuration
def get_backend_catalog_url() -> str:
    return os.getenv("BACKEND_CATALOG_URL", "http://iceberg-rest:8182").rstrip("/")

PRIVACY_K_THRESHOLD = float(os.getenv("PRIVACY_K_THRESHOLD", "5.0"))
DEFAULT_QUASI_IDENTIFIERS = [
    q.strip() for q in os.getenv("QUASI_IDENTIFIERS", "age,hours_per_week,hours-per-week,education_num").split(",")
]

# Field ID mappings fallback (if not extracted from Iceberg schema)
DEFAULT_FIELD_ID_MAP = {
    "age": 1,
    "hours_per_week": 2,
    "hours-per-week": 2,
    "education_num": 3,
    "capital_gain": 4,
}

# Global evaluation history for inspection & diagnostics
evaluation_history: List[Dict[str, Any]] = []

# Persistent clients & engines
storage_reader: StorageReader = StorageReader()
drift_estimator: MaxEntMondrianEstimator = MaxEntMondrianEstimator(k_threshold=PRIVACY_K_THRESHOLD)
http_client: httpx.AsyncClient = httpx.AsyncClient(timeout=60.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global http_client, storage_reader, drift_estimator
    if http_client.is_closed:
        http_client = httpx.AsyncClient(timeout=60.0)
    logger.info(f"Interceptor started. Backend Catalog: {get_backend_catalog_url()}, Privacy Threshold: k={PRIVACY_K_THRESHOLD}")
    yield
    if not http_client.is_closed:
        await http_client.aclose()


app = FastAPI(
    title="Iceberg REST Privacy Drift Interceptor",
    description="Inline O(1) MaxEnt Mondrian k-Anonymity Evaluator for Apache Iceberg",
    version="1.0.0",
    lifespan=lifespan
)


def extract_schema_field_ids(payload: Dict[str, Any]) -> Dict[str, int]:
    """
    Extracts column name -> field_id mapping from table metadata or commit updates.
    """
    field_map = dict(DEFAULT_FIELD_ID_MAP)
    updates = payload.get("updates", [])
    for upd in updates:
        action = upd.get("action")
        if action in ("add-schema", "set-current-schema"):
            schema = upd.get("schema", {})
            fields = schema.get("fields", [])
            for f in fields:
                fname = f.get("name", "").lower().replace("-", "_")
                fid = f.get("id")
                if fid is not None:
                    field_map[fname] = fid
                    field_map[f.get("name")] = fid
    return field_map


def inspect_commit_for_privacy_drift(
    table_name: str,
    payload: Dict[str, Any]
) -> Tuple[bool, DriftEvaluationResult]:
    """
    Parses manifest files and Puffin statistics from the CommitTableRequest payload
    and executes the MaxEnt Mondrian algorithm in O(1) time.
    """
    updates = payload.get("updates", [])
    field_map = extract_schema_field_ids(payload)

    manifest_list_uris: List[str] = []
    manifest_uris: List[str] = []
    puffin_uris: List[str] = []
    snapshot_records: int = 0

    for upd in updates:
        action = upd.get("action", "")

        # Detect snapshot addition
        if action == "add-snapshot":
            snapshot = upd.get("snapshot", {})
            m_list = snapshot.get("manifest-list")
            if m_list:
                manifest_list_uris.append(m_list)

            # Direct manifests if present
            direct_manifests = snapshot.get("manifests", [])
            manifest_uris.extend(direct_manifests)

            summary = snapshot.get("summary", {})
            if "added-records" in summary:
                try:
                    snapshot_records = int(summary["added-records"])
                except Exception:
                    pass

        # Detect statistics / puffin files
        elif action == "set-statistics":
            stats = upd.get("statistics", {})
            s_path = stats.get("statistics-path")
            if s_path:
                puffin_uris.append(s_path)

    # If no snapshot addition or manifest list (e.g. metadata-only commit or table property change), approve
    if not manifest_list_uris and not manifest_uris:
        logger.info(f"[{table_name}] Non-data commit (metadata/property update). Passing through.")
        dummy_result = DriftEvaluationResult(
            is_compliant=True,
            k_threshold=PRIVACY_K_THRESHOLD,
            k_estimated=999.0,
            total_records=0,
            dimension_count=0,
            mbr_volume=0.0,
            joint_cardinality=0.0,
            quasi_identifiers=[],
            column_details={},
            violation_reason=None
        )
        return True, dummy_result

    # 1. Fetch and parse Puffin Statistics (Theta sketches) if available
    field_ndvs: Dict[int, float] = {}
    for p_uri in puffin_uris:
        try:
            puffin_data = storage_reader.read_bytes(p_uri)
            parsed_ndvs = PuffinParser.parse_puffin_bytes(puffin_data)
            field_ndvs.update(parsed_ndvs)
            logger.info(f"[{table_name}] Successfully parsed Puffin file {p_uri}: NDVs = {parsed_ndvs}")
        except Exception as e:
            logger.warning(f"[{table_name}] Failed to read/parse Puffin file {p_uri}: {e}")

    # 2. Resolve manifest files from Manifest Lists
    all_manifest_paths = list(manifest_uris)
    for ml_uri in manifest_list_uris:
        try:
            ml_data = storage_reader.read_bytes(ml_uri)
            manifest_records = ManifestParser.parse_manifest_list_bytes(ml_data)
            for mr in manifest_records:
                m_path = mr.get("manifest_path")
                if m_path:
                    all_manifest_paths.append(m_path)
            logger.info(f"[{table_name}] Parsed manifest-list {ml_uri}, found {len(manifest_records)} manifests.")
        except Exception as e:
            logger.warning(f"[{table_name}] Failed to read manifest-list {ml_uri}: {e}")

    # 3. Parse manifest files (Avro) and aggregate quasi-identifier MBR bounds
    all_entries = []
    for m_path in all_manifest_paths:
        try:
            m_data = storage_reader.read_bytes(m_path)
            entries = ManifestParser.parse_manifest_bytes(m_data)
            all_entries.extend(entries)
            logger.info(f"[{table_name}] Parsed manifest {m_path}: {len(entries)} data files.")
        except Exception as e:
            logger.warning(f"[{table_name}] Failed to read manifest {m_path}: {e}")

    # 4. Map quasi-identifiers deduplicated by field_id
    target_qis: Dict[str, int] = {}
    seen_fids = set()
    for q in DEFAULT_QUASI_IDENTIFIERS:
        norm_q = q.lower().replace("-", "_")
        for f_name, fid in field_map.items():
            if f_name.lower().replace("-", "_") == norm_q:
                if fid not in seen_fids:
                    target_qis[norm_q] = fid
                    seen_fids.add(fid)
                break

    if not target_qis:
        target_qis = {"age": 1, "hours_per_week": 2}

    total_records, aggregated_bounds = ManifestParser.aggregate_bounds(all_entries, target_qis)
    if total_records == 0 and snapshot_records > 0:
        total_records = snapshot_records

    # Map NDVs to quasi-identifier names
    col_ndvs_by_name: Dict[str, float] = {}
    for q_name, fid in target_qis.items():
        if fid in field_ndvs:
            col_ndvs_by_name[q_name] = field_ndvs[fid]

    # 5. Execute MaxEnt Mondrian Privacy Drift Algorithm in O(1)
    eval_result = drift_estimator.evaluate_manifest_entries(
        total_record_count=total_records,
        aggregated_bounds=aggregated_bounds,
        column_ndvs=col_ndvs_by_name
    )

    return eval_result.is_compliant, eval_result


# ---------------------------------------------------------------------------
# API Gateway Endpoints & Proxying
# ---------------------------------------------------------------------------

@app.get("/health")
def health_check():
    return {
        "status": "HEALTHY",
        "service": "iceberg-privacy-drift-interceptor",
        "k_threshold": PRIVACY_K_THRESHOLD,
        "backend_catalog": get_backend_catalog_url()
    }


@app.get("/drift/history")
def get_drift_history():
    """Returns the history of intercepted commit evaluations."""
    return {"evaluations": evaluation_history}


@app.post("/drift/evaluate-direct")
def direct_drift_eval(payload: Dict[str, Any]):
    """Diagnostic endpoint to directly test MaxEnt evaluation on raw parameters."""
    record_count = payload.get("record_count", 0)
    columns_data = payload.get("columns", [])
    cols = [
        ColumnBounds(
            column_id=c.get("column_id", i),
            column_name=c.get("column_name", f"col_{i}"),
            lower_bound=float(c.get("lower_bound", 0)),
            upper_bound=float(c.get("upper_bound", 0)),
            ndv=c.get("ndv")
        )
        for i, c in enumerate(columns_data)
    ]
    res = drift_estimator.estimate_density(record_count, cols)
    return res.to_dict()


# Intercept Table Commit Endpoints:
# 1. POST /v1/namespaces/{ns}/tables/{table}
# 2. POST /v1/catalogs/{catalog}/namespaces/{ns}/tables/{table}
# 3. POST /v1/{prefix:path}/namespaces/{ns}/tables/{table}
@app.post("/v1/namespaces/{namespace}/tables/{table}")
@app.post("/v1/catalogs/{catalog}/namespaces/{namespace}/tables/{table}")
async def intercept_table_commit(
    request: Request,
    namespace: str,
    table: str,
    catalog: Optional[str] = None
):
    """
    Intercepts CommitTableRequest.
    Validates k-anonymity density in O(1) time.
    Rejects with HTTP 400 Bad Request on privacy drift violation (NEVER HTTP 409).
    Forwards approved requests to backend Iceberg REST catalog.
    """
    body_bytes = await request.body()
    try:
        payload = json.loads(body_bytes.decode("utf-8"))
    except Exception:
        payload = {}

    table_full_name = f"{namespace}.{table}"
    logger.info(f"Intercepted commit request for table: {table_full_name}")

    # Perform Inline Privacy Drift Evaluation
    is_compliant, eval_result = inspect_commit_for_privacy_drift(table_full_name, payload)

    eval_record = {
        "table": table_full_name,
        "evaluation": eval_result.to_dict(),
        "timestamp": None,
    }
    evaluation_history.append(eval_record)

    if not is_compliant:
        logger.warning(
            f"[REJECTED] {table_full_name} BLOCKED! k_est={eval_result.k_estimated:.4f} < {eval_result.k_threshold:.1f}. "
            f"Reason: {eval_result.violation_reason}"
        )
        # CRITICAL PROTOCOL RULE:
        # Return HTTP 400 Bad Request with IcebergErrorResponse schema.
        # DO NOT return HTTP 409 Conflict (which triggers OCC infinite retry loop in Spark).
        error_response = {
            "error": {
              "message": eval_result.violation_reason or "Privacy Drift Violation: Estimated k-anonymity drops below threshold.",
              "type": "PrivacyDriftViolationException",
              "code": 400,
              "details": eval_result.to_dict()
            }
        }
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content=error_response
        )

    logger.info(
        f"[APPROVED] {table_full_name} ACCEPTED. k_est={eval_result.k_estimated:.4f} >= {eval_result.k_threshold:.1f}. Forwarding to backend."
    )

    # Forward to backend REST Catalog
    return await forward_to_backend(request, body_bytes)


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "HEAD", "PATCH"])
async def catch_all_proxy(request: Request, path: str):
    """
    Transparent reverse-proxy for all other Iceberg REST Catalog endpoints
    (e.g., config, namespaces, get-table, create-table).
    """
    body_bytes = await request.body()
    return await forward_to_backend(request, body_bytes, override_path=path)


async def forward_to_backend(request: Request, body_bytes: bytes, override_path: Optional[str] = None) -> Response:
    """
    Forwards an HTTP request to the backend Iceberg REST catalog.
    """
    backend_url = get_backend_catalog_url()
    target_path = override_path if override_path is not None else request.url.path
    url = f"{backend_url}/{target_path.lstrip('/')}"
    if request.url.query:
        url = f"{url}?{request.url.query}"

    # Forward headers excluding host
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("content-length", None)

    try:
        backend_resp = await http_client.request(
            method=request.method,
            url=url,
            headers=headers,
            content=body_bytes,
        )

        response_headers = dict(backend_resp.headers)
        # Filter hop-by-hop headers
        response_headers.pop("content-encoding", None)
        response_headers.pop("content-length", None)
        response_headers.pop("transfer-encoding", None)

        return Response(
            content=backend_resp.content,
            status_code=backend_resp.status_code,
            headers=response_headers,
            media_type=backend_resp.headers.get("content-type"),
        )
    except httpx.RequestError as exc:
        logger.error(f"Backend proxy connection error: {exc}")
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={
                "error": {
                    "message": f"Catalog Interceptor could not connect to backend Iceberg REST Catalog at {backend_url}: {str(exc)}",
                    "type": "BadGatewayException",
                    "code": 502
                }
            }
        )

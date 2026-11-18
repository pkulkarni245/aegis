"""
mock_iceberg_catalog.py
=======================
Lightweight, compliant Mock Apache Iceberg REST Catalog implementation in FastAPI.
Used for local execution and testing when external Docker/Iceberg-REST container is not available.
"""

import os
import json
import time
from typing import Dict, Any, Optional
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

mock_catalog_app = FastAPI(title="Mock Iceberg REST Catalog", version="1.6.0")

# In-memory catalog state
catalog_namespaces = [["default"]]
catalog_tables: Dict[str, Dict[str, Any]] = {}


@mock_catalog_app.get("/v1/config")
def get_config():
    return {
        "defaults": {
            "warehouse": "/tmp/warehouse",
        },
        "overrides": {}
    }


@mock_catalog_app.get("/v1/namespaces")
def list_namespaces():
    return {"namespaces": catalog_namespaces}


@mock_catalog_app.post("/v1/namespaces")
async def create_namespace(request: Request):
    data = await request.json()
    ns = data.get("namespace", ["default"])
    if ns not in catalog_namespaces:
        catalog_namespaces.append(ns)
    return {"namespace": ns, "properties": {}}


@mock_catalog_app.get("/v1/namespaces/{namespace}/tables")
def list_tables(namespace: str):
    matching = []
    for full_name in catalog_tables:
        ns_part, t_part = full_name.split(".", 1)
        if ns_part == namespace:
            matching.append({"namespace": [namespace], "name": t_part})
    return {"identifiers": matching}


@mock_catalog_app.post("/v1/namespaces/{namespace}/tables")
async def create_table(namespace: str, request: Request):
    payload = await request.json()
    table_name = payload.get("name", "adult_census")
    full_name = f"{namespace}.{table_name}"
    schema = payload.get("schema", {})
    properties = payload.get("properties", {})

    metadata = {
        "format-version": 2,
        "table-uuid": "mock-uuid-12345",
        "location": f"/tmp/warehouse/{namespace}/{table_name}",
        "last-updated-ms": int(time.time() * 1000),
        "last-column-id": len(schema.get("fields", [])),
        "schema": schema,
        "current-schema-id": 0,
        "schemas": [schema],
        "partition-spec": [],
        "default-spec-id": 0,
        "partition-specs": [{"spec-id": 0, "fields": []}],
        "current-snapshot-id": -1,
        "snapshots": [],
        "snapshot-log": [],
        "metadata-log": [],
        "properties": properties
    }
    catalog_tables[full_name] = metadata
    return {
        "metadata-location": f"/tmp/warehouse/{namespace}/{table_name}/metadata/v1.json",
        "metadata": metadata
    }


@mock_catalog_app.get("/v1/namespaces/{namespace}/tables/{table}")
def get_table(namespace: str, table: str):
    full_name = f"{namespace}.{table}"
    if full_name not in catalog_tables:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"error": {"message": f"Table {full_name} not found", "type": "NoSuchTableException", "code": 404}}
        )
    return {
        "metadata-location": f"/tmp/warehouse/{namespace}/{table}/metadata/v1.json",
        "metadata": catalog_tables[full_name]
    }


@mock_catalog_app.post("/v1/namespaces/{namespace}/tables/{table}")
async def commit_table(namespace: str, table: str, request: Request):
    full_name = f"{namespace}.{table}"
    if full_name not in catalog_tables:
        # Auto-create if not present for mock convenience
        catalog_tables[full_name] = {
            "format-version": 2,
            "table-uuid": "mock-uuid-12345",
            "location": f"/tmp/warehouse/{namespace}/{table}",
            "snapshots": []
        }

    payload = await request.json()
    updates = payload.get("updates", [])
    current_meta = catalog_tables[full_name]

    for upd in updates:
        if upd.get("action") == "add-snapshot":
            snap = upd.get("snapshot", {})
            current_meta["snapshots"].append(snap)
            current_meta["current-snapshot-id"] = snap.get("snapshot-id", 1001)

    v_num = len(current_meta["snapshots"]) + 1
    return {
        "metadata-location": f"/tmp/warehouse/{namespace}/{table}/metadata/v{v_num}.json",
        "metadata": current_meta
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(mock_catalog_app, host="127.0.0.1", port=8182)

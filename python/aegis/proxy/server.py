"""Iceberg REST catalog proxy implementation per AEG-ADP-021 and AEG-ADP-022.

Intercepts CommitTableRequest, evaluates newly added data files against the privacy gate,
returns HTTP 400 (never 409) on rejection, and removes rejected staging files.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import pyarrow.parquet as pq

if TYPE_CHECKING:
    from aegis.gate import AegisGate

logger = logging.getLogger("aegis.proxy")

# Regex matching REST catalog table commit requests:
# POST /v1/{prefix}/namespaces/{ns}/tables/{table} or POST /v1/namespaces/{ns}/tables/{table}
TABLE_COMMIT_PATTERN = re.compile(
    r"^/v1/(?:(?P<prefix>[^/]+)/)?namespaces/(?P<namespace>[^/]+)/tables/(?P<table>[^/]+)$"
)


class IcebergProxyHandler(BaseHTTPRequestHandler):
    """HTTP handler proxying REST catalog requests and intercepting table commits."""

    server: IcebergProxyServer  # type hint for server property

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress default stdout logging in favor of standard aegis logger."""
        logger.debug(
            "%s - - [%s] %s", self.address_string(), self.log_date_time_string(), format % args
        )

    def handle_one_request(self) -> None:
        """Handle a single HTTP request, recording arrival time for AEG-ADV-006."""
        self._start_time = time.monotonic()
        super().handle_one_request()

    def end_headers(self) -> None:
        """Enforce response-time floor before emitting headers and payload per AEG-ADV-006."""
        min_floor = getattr(self.server, "min_response_time_seconds", 0.0)
        if min_floor > 0.0 and hasattr(self, "_start_time"):
            elapsed = time.monotonic() - self._start_time
            if elapsed < min_floor:
                time.sleep(min_floor - elapsed)
        super().end_headers()

    def do_POST(self) -> None:
        """Handle POST requests, intercepting CommitTableRequest."""
        match = TABLE_COMMIT_PATTERN.match(self.path)
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len) if content_len > 0 else b""
        staged_plan = None

        if match and self.server.should_intercept_commits:
            try:
                commit_data = json.loads(body.decode("utf-8")) if body else {}
                with self.server.gate._commit_lock:
                    rejected, reason, quarantined_files = self.server.evaluate_commit(commit_data)
                    staged_plan = getattr(self.server, "_staged_plan", None)
                if rejected:
                    # AEG-ADP-021: Return HTTP 400 with structured body (never 409!)
                    error_resp = {
                        "error": {
                            "message": f"Commit rejected by Aegis privacy gate: {reason}",
                            "type": "PrivacyPolicyViolationException",
                            "code": 400,
                            "reason": reason,
                        }
                    }
                    # AEG-ADP-022: Delete rejected candidate data files before response
                    for file_path in quarantined_files:
                        try:
                            p = Path(file_path)
                            if p.exists() and p.is_file():
                                p.unlink(missing_ok=True)
                                logger.info("Removed rejected staging data file: %s", file_path)
                        except Exception as del_err:
                            logger.warning(
                                "Could not delete rejected staging file %s: %s",
                                file_path,
                                del_err,
                            )

                    # AEG-ADP-021: Return HTTP 400 with structured body (never 409!)
                    resp_bytes = json.dumps(error_resp).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp_bytes)))
                    self.end_headers()
                    self.wfile.write(resp_bytes)
                    return
            except Exception as exc:
                logger.error("Error evaluating Iceberg commit: %s", exc)
                error_resp = {
                    "error": {
                        "message": f"Internal error evaluating commit: {exc}",
                        "type": "PrivacyGateInternalErrorException",
                        "code": 500,
                    }
                }
                resp_bytes = json.dumps(error_resp).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)
                return

        # Forward upstream - Invariant I2 (Increment-After-Commit)
        success = self._forward_upstream("POST", body)
        if success and staged_plan is not None and self.server.gate.engine is not None:
            with self.server.gate._commit_lock:
                engine = self.server.gate.engine
                batch_id = f"iceberg-{int(time.time() * 1000000)}"
                engine.apply(staged_plan, batch_id)
                if self.server.gate._ledger is not None:
                    self.server.gate._ledger.append_entry(
                        event_type="ADMIT",
                        batch_id=batch_id,
                        policy_hash=engine.policy_hash(),
                        watermark_before=engine.watermark(),
                        watermark_after=engine.watermark(),
                        counts=dict(staged_plan.counts),
                        reasons={},
                    )
                if self.server.gate._snapshotter is not None:
                    try:
                        self.server.gate._snapshotter.write_snapshot_now()
                    except Exception:
                        pass

    def do_GET(self) -> None:
        self._forward_upstream("GET", None)

    def do_HEAD(self) -> None:
        self._forward_upstream("HEAD", None)

    def do_DELETE(self) -> None:
        self._forward_upstream("DELETE", None)

    def _forward_upstream(self, method: str, body: Optional[bytes]) -> bool:
        """Forward request to upstream catalog or return mock success if upstream is mock."""
        upstream_url = self.server.upstream_url
        if not upstream_url or upstream_url == "mock":
            # In mock/offline mode, return empty 200 OK
            mock_resp = json.dumps({"status": "ok", "metadata": {}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(mock_resp)))
            self.end_headers()
            self.wfile.write(mock_resp)
            return True

        target_url = f"{upstream_url.rstrip('/')}{self.path}"
        try:
            req = urllib.request.Request(target_url, data=body, method=method)
            for k, v in self.headers.items():
                if k.lower() not in ("host", "content-length"):
                    req.add_header(k, v)

            with urllib.request.urlopen(req, timeout=10.0) as resp:
                resp_data = resp.read()
                self.send_response(resp.status)
                for hk, hv in resp.headers.items():
                    self.send_header(hk, hv)
                self.end_headers()
                self.wfile.write(resp_data)
                return bool(200 <= resp.status < 300)
        except urllib.error.HTTPError as he:
            err_data = he.read()
            self.send_response(he.code)
            for hk, hv in he.headers.items():
                self.send_header(hk, hv)
            self.end_headers()
            self.wfile.write(err_data)
            return False
        except Exception as exc:
            err_resp = json.dumps({"error": str(exc)}).encode("utf-8")
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(err_resp)))
            self.end_headers()
            self.wfile.write(err_resp)
            return False


class IcebergProxyServer(HTTPServer):
    """Custom HTTPServer holding Aegis gate and catalog routing state."""

    def __init__(
        self,
        server_address: tuple[str, int],
        gate: AegisGate,
        upstream_url: str = "mock",
        min_response_time_ms: float = 0.0,
    ) -> None:
        super().__init__(server_address, IcebergProxyHandler)
        self.gate = gate
        self.upstream_url = upstream_url
        self.should_intercept_commits = True
        self.min_response_time_seconds = max(0.0, min_response_time_ms / 1000.0)

    def evaluate_commit(self, commit_data: dict[str, Any]) -> tuple[bool, str, list[str]]:
        """Evaluate a CommitTableRequest.

        Returns (is_rejected: bool, reason: str, files_to_delete: list[str]).
        """
        self._staged_plan = None
        # Extract candidate files from updates
        added_files: list[str] = []
        updates = commit_data.get("updates", [])
        for u in updates:
            action = u.get("action")
            if action == "add-snapshot":
                snapshot = u.get("snapshot", {})
                # Direct data file paths if embedded or passed
                for f in snapshot.get("data-files", []):
                    added_files.append(str(f))
                for f in snapshot.get("added-data-files", []):
                    added_files.append(str(f))
            elif "data_file" in u:
                added_files.append(str(u["data_file"]))
            elif "data_files" in u:
                for f in u["data_files"]:
                    added_files.append(str(f))

        if "staged_data_files" in commit_data:
            for f in commit_data["staged_data_files"]:
                added_files.append(str(f))

        if not added_files:
            return False, "", []

        # Read QI columns of candidate parquet data files
        qi_cols = [str(q["column"]) for q in self.gate.policy.quasi_identifiers]
        tables = []
        existing_files = []
        for file_path in added_files:
            p = Path(file_path)
            if p.exists():
                existing_files.append(file_path)
                try:
                    tbl = pq.read_table(file_path, columns=qi_cols)
                    tables.append(tbl)
                except Exception as e:
                    logger.warning("Could not read parquet file %s: %s", file_path, e)

        if not tables:
            return False, "", existing_files

        # Combine tables and evaluate batch
        import pyarrow as pa

        combined_table = pa.concat_tables(tables)
        if combined_table.num_rows == 0:
            return False, "", existing_files

        rb = combined_table.combine_chunks().to_batches()[0]
        plan = self.gate.engine.evaluate(  # type: ignore[union-attr]
            rb,
            "iceberg_commit_probe",
            batch_id_column=False,
            path="auto",
            release=False,
        )

        q_count = plan.counts.get("quarantined", 0)
        if q_count > 0:
            first_reason = next((r for r in plan.row_reasons.to_pylist() if r), "BELOW_K")
            return True, first_reason, existing_files

        # Increment-After-Commit: Do not mutate engine here.
        # Plan is staged and will be applied by handler only after upstream storage commit succeeds.
        self._staged_plan = plan
        return False, "", existing_files


class IcebergCatalogProxy:
    """Iceberg REST Catalog Proxy controller (AEG-ADP-021, AEG-ADP-022)."""

    def __init__(
        self,
        gate: AegisGate,
        *,
        upstream_url: str = "mock",
        host: str = "127.0.0.1",
        port: int = 8181,
        min_response_time_ms: float = 0.0,
    ) -> None:
        self.gate = gate
        self.upstream_url = upstream_url
        self.host = host
        self.port = port
        self.min_response_time_ms = min_response_time_ms
        self.server: Optional[IcebergProxyServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Start the proxy server in a background thread."""
        if self.server is not None:
            return
        self.server = IcebergProxyServer(
            (self.host, self.port),
            self.gate,
            self.upstream_url,
            min_response_time_ms=self.min_response_time_ms,
        )
        self._thread = threading.Thread(
            target=self.server.serve_forever,
            name="iceberg-proxy",
            daemon=True,
        )
        self._thread.start()
        logger.info("Iceberg catalog proxy listening on http://%s:%d", self.host, self.port)

    def stop(self) -> None:
        """Shutdown proxy server."""
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None
        logger.info("Iceberg catalog proxy stopped")

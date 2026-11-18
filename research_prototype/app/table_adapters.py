"""
Format-agnostic lakehouse table adapters.
Provides uniform metadata extraction and commit coordination for
Apache Iceberg and Delta Lake tables.
"""

import os
import json
import abc
from typing import Dict, List, Tuple, Any, Optional
import pyarrow as pa
import pyarrow.parquet as pq
from deltalake import DeltaTable, write_deltalake

from app.zorder_privacy_engine import PrivacyZBound, ZBoundManifest, ZOrderPrivacyEngine


class TableMetadataAdapter(abc.ABC):
    """Abstract base for lakehouse catalog & storage adapters."""

    def __init__(self, table_uri: str, qi_columns: List[str], k_threshold: int = 5):
        self.table_uri = table_uri
        self.qi_columns = qi_columns
        self.k = k_threshold
        self.engine = ZOrderPrivacyEngine(qi_columns=qi_columns, k_threshold=k_threshold)

    @abc.abstractmethod
    def load_active_manifest(self) -> ZBoundManifest:
        pass

    @abc.abstractmethod
    def evaluate_incoming_files(self, file_paths: List[str]) -> Any:
        pass

    @abc.abstractmethod
    def persist_commit(self, file_paths: List[str], new_bounds: List[PrivacyZBound]) -> bool:
        pass


class DeltaLakeFormatAdapter(TableMetadataAdapter):
    """
    Real Delta Lake integration using the deltalake library.
    Extracts AddFile stats from _delta_log/ and tracks Z-bounds in sidecar manifest.
    """

    def __init__(self, table_uri: str, qi_columns: List[str], k_threshold: int = 5):
        super().__init__(table_uri, qi_columns, k_threshold)
        self.manifest_path = os.path.join(table_uri, "_delta_log", "privacy_manifest.json")

    def _ensure_initialized(self):
        # if delta table doesn't exist, create an empty one
        if not os.path.exists(os.path.join(self.table_uri, "_delta_log")):
            os.makedirs(os.path.join(self.table_uri, "_delta_log"), exist_ok=True)

    def load_active_manifest(self) -> ZBoundManifest:
        if os.path.exists(self.manifest_path):
            try:
                with open(self.manifest_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                manifest = ZBoundManifest(
                    snapshot_id=data.get("snapshot_id", 0),
                    k_threshold=data.get("k_threshold", self.k)
                )
                for b in data.get("safe_intervals", []):
                    manifest.safe_intervals.append(PrivacyZBound(**b))
                for b in data.get("unsafe_intervals", []):
                    manifest.unsafe_intervals.append(PrivacyZBound(**b))
                manifest.sort_and_compact()
                self.engine.manifest = manifest
                if "encoder_stats" in data:
                    self.engine.encoder.column_stats = data["encoder_stats"]
                return manifest
            except Exception:
                pass

        # default empty manifest
        manifest = ZBoundManifest(snapshot_id=0, k_threshold=self.k)
        self.engine.manifest = manifest
        return manifest

    def save_manifest(self, manifest: ZBoundManifest):
        os.makedirs(os.path.dirname(self.manifest_path), exist_ok=True)
        payload = {
            "snapshot_id": manifest.snapshot_id,
            "k_threshold": manifest.k_threshold,
            "safe_intervals": [
                {
                    "file_uri": b.file_uri,
                    "z_min": b.z_min,
                    "z_max": b.z_max,
                    "record_count": b.record_count,
                    "is_safe": b.is_safe,
                    "metadata": b.metadata
                }
                for b in manifest.safe_intervals
            ],
            "unsafe_intervals": [
                {
                    "file_uri": b.file_uri,
                    "z_min": b.z_min,
                    "z_max": b.z_max,
                    "record_count": b.record_count,
                    "is_safe": b.is_safe,
                    "metadata": b.metadata
                }
                for b in manifest.unsafe_intervals
            ],
            "encoder_stats": self.engine.encoder.column_stats
        }
        with open(self.manifest_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def append_data(self, data: pa.Table, enforce_privacy: bool = True) -> Tuple[bool, Any]:
        self._ensure_initialized()
        self.load_active_manifest()
        # only initialize encoder if not previously fitted
        if not self.engine.encoder.column_stats:
            self.engine.fit_schema(data)

        # evaluate batch against existing historical domain
        eval_result = self.engine.evaluate_candidate_batch(data, allow_micro_scans=True)
        if enforce_privacy and not eval_result.is_compliant:
            return False, eval_result

        # if compliant, write to delta table using deltalake
        write_deltalake(
            self.table_uri,
            data,
            mode="append"
        )

        # register new file in privacy manifest
        dt = DeltaTable(self.table_uri)
        current_version = dt.version()
        
        # update bounds for newly added records
        bound = self.engine.register_file(
            file_uri=f"delta_v{current_version}",
            table=data
        )
        self.engine.manifest.snapshot_id = current_version
        self.save_manifest(self.engine.manifest)

        return True, eval_result

    def evaluate_incoming_files(self, file_paths: List[str]) -> Any:
        # evaluate incoming parquet files without committing
        tables = [pq.read_table(fp) for fp in file_paths]
        combined = pa.concat_tables(tables) if tables else pa.Table.from_pylist([])
        return self.engine.evaluate_candidate_batch(combined)

    def persist_commit(self, file_paths: List[str], new_bounds: List[PrivacyZBound]) -> bool:
        for b in new_bounds:
            self.engine.manifest.add_interval(b)
        self.save_manifest(self.engine.manifest)
        return True


class IcebergFormatAdapter(TableMetadataAdapter):
    """
    Apache Iceberg integration adapter. Reads manifest files and tracks Z-bounds
    in metadata companion storage.
    """

    def __init__(self, table_uri: str, qi_columns: List[str], k_threshold: int = 5):
        super().__init__(table_uri, qi_columns, k_threshold)
        self.metadata_dir = os.path.join(table_uri, "metadata")
        self.manifest_path = os.path.join(self.metadata_dir, "privacy_zbounds.json")

    def load_active_manifest(self) -> ZBoundManifest:
        if os.path.exists(self.manifest_path):
            try:
                with open(self.manifest_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                manifest = ZBoundManifest(
                    snapshot_id=data.get("snapshot_id", 0),
                    k_threshold=data.get("k_threshold", self.k)
                )
                for b in data.get("safe_intervals", []):
                    manifest.safe_intervals.append(PrivacyZBound(**b))
                for b in data.get("unsafe_intervals", []):
                    manifest.unsafe_intervals.append(PrivacyZBound(**b))
                manifest.sort_and_compact()
                self.engine.manifest = manifest
                return manifest
            except Exception:
                pass

        manifest = ZBoundManifest(snapshot_id=0, k_threshold=self.k)
        self.engine.manifest = manifest
        return manifest

    def save_manifest(self, manifest: ZBoundManifest):
        os.makedirs(self.metadata_dir, exist_ok=True)
        payload = {
            "snapshot_id": manifest.snapshot_id,
            "k_threshold": manifest.k_threshold,
            "safe_intervals": [
                {
                    "file_uri": b.file_uri,
                    "z_min": b.z_min,
                    "z_max": b.z_max,
                    "record_count": b.record_count,
                    "is_safe": b.is_safe,
                    "metadata": b.metadata
                }
                for b in manifest.safe_intervals
            ],
            "unsafe_intervals": [
                {
                    "file_uri": b.file_uri,
                    "z_min": b.z_min,
                    "z_max": b.z_max,
                    "record_count": b.record_count,
                    "is_safe": b.is_safe,
                    "metadata": b.metadata
                }
                for b in manifest.unsafe_intervals
            ]
        }
        with open(self.manifest_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)

    def evaluate_incoming_files(self, file_paths: List[str]) -> Any:
        tables = [pq.read_table(fp) for fp in file_paths]
        combined = pa.concat_tables(tables) if tables else pa.Table.from_pylist([])
        return self.engine.evaluate_candidate_batch(combined)

    def persist_commit(self, file_paths: List[str], new_bounds: List[PrivacyZBound]) -> bool:
        for b in new_bounds:
            self.engine.manifest.add_interval(b)
        self.save_manifest(self.engine.manifest)
        return True

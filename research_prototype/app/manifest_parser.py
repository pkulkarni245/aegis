"""
manifest_parser.py
==================
Parser and decoder for Apache Iceberg manifest lists and manifest files (Avro format).
Extracts column lower_bounds, upper_bounds, null counts, and record counts for
Quasi-Identifier columns in O(manifest_entries) time.
"""

import io
import struct
from typing import Dict, List, Optional, Tuple, Any, Union
import fastavro


# Iceberg Manifest Entry Status codes
STATUS_EXISTING = 0
STATUS_ADDED = 1
STATUS_DELETED = 2


def decode_iceberg_bound(raw_bytes: bytes, type_hint: str = "int") -> Union[int, float, str, bool]:
    """
    Decodes binary-encoded Iceberg lower_bounds / upper_bounds.
    Iceberg serializes primitive bounds into single-value binary representations.
    """
    if raw_bytes is None or len(raw_bytes) == 0:
        return 0

    if type_hint in ("int", "date"):
        if len(raw_bytes) == 4:
            return struct.unpack("<i", raw_bytes)[0]
        elif len(raw_bytes) == 8:
            return struct.unpack("<q", raw_bytes)[0]
        return int.from_bytes(raw_bytes, byteorder="little", signed=True)

    elif type_hint in ("long", "timestamp", "timestamptz"):
        if len(raw_bytes) == 8:
            return struct.unpack("<q", raw_bytes)[0]
        elif len(raw_bytes) == 4:
            return struct.unpack("<i", raw_bytes)[0]
        return int.from_bytes(raw_bytes, byteorder="little", signed=True)

    elif type_hint == "float":
        if len(raw_bytes) == 4:
            return struct.unpack("<f", raw_bytes)[0]
        return float(struct.unpack("<d", raw_bytes)[0])

    elif type_hint == "double":
        if len(raw_bytes) == 8:
            return struct.unpack("<d", raw_bytes)[0]
        return float(struct.unpack("<f", raw_bytes)[0])

    elif type_hint == "string":
        return raw_bytes.decode("utf-8", errors="replace")

    elif type_hint == "boolean":
        return raw_bytes[0] != 0

    # Auto-detect heuristic based on byte length
    if len(raw_bytes) == 4:
        return struct.unpack("<i", raw_bytes)[0]
    elif len(raw_bytes) == 8:
        return struct.unpack("<q", raw_bytes)[0]
    else:
        try:
            return raw_bytes.decode("utf-8")
        except Exception:
            return int.from_bytes(raw_bytes, byteorder="little", signed=True)


def encode_iceberg_bound(value: Union[int, float, str, bool], type_hint: str = "int") -> bytes:
    """Encodes a primitive value to Iceberg binary bound format."""
    if type_hint in ("int", "date"):
        return struct.pack("<i", int(value))
    elif type_hint in ("long", "timestamp"):
        return struct.pack("<q", int(value))
    elif type_hint == "float":
        return struct.pack("<f", float(value))
    elif type_hint == "double":
        return struct.pack("<d", float(value))
    elif type_hint == "string":
        return str(value).encode("utf-8")
    elif type_hint == "boolean":
        return b"\x01" if value else b"\x00"
    return struct.pack("<i", int(value))


class ManifestParser:
    """
    Parses Iceberg Manifest List and Manifest Avro files.
    """

    @staticmethod
    def parse_manifest_list_bytes(data: bytes) -> List[Dict[str, Any]]:
        """
        Parses an Iceberg manifest list Avro file.
        Returns a list of manifest file metadata dictionaries.
        """
        reader = fastavro.reader(io.BytesIO(data))
        manifests = []
        for record in reader:
            manifests.append(record)
        return manifests

    @staticmethod
    def parse_manifest_bytes(
        data: bytes,
        field_type_map: Optional[Dict[int, str]] = None
    ) -> List[Dict[str, Any]]:
        """
        Parses an Iceberg manifest Avro file.
        Extracts each data file's record count, decoded lower bounds, and decoded upper bounds.
        """
        if field_type_map is None:
            field_type_map = {}

        reader = fastavro.reader(io.BytesIO(data))
        entries = []

        for record in reader:
            status = record.get("status", STATUS_ADDED)
            data_file = record.get("data_file", {})
            record_count = data_file.get("record_count", 0)
            file_path = data_file.get("file_path", "")

            raw_lower = data_file.get("lower_bounds") or {}
            raw_upper = data_file.get("upper_bounds") or {}
            null_counts = data_file.get("null_value_counts") or {}
            value_counts = data_file.get("value_counts") or {}

            decoded_lower = {}
            decoded_upper = {}

            # Handle lower_bounds map (key: field_id, value: bytes)
            if isinstance(raw_lower, dict):
                for k, v in raw_lower.items():
                    fid = int(k)
                    hint = field_type_map.get(fid, "int")
                    decoded_lower[fid] = decode_iceberg_bound(v, hint)
            elif isinstance(raw_lower, list):
                for item in raw_lower:
                    fid = int(item.get("key", 0))
                    val = item.get("value", b"")
                    hint = field_type_map.get(fid, "int")
                    decoded_lower[fid] = decode_iceberg_bound(val, hint)

            # Handle upper_bounds map
            if isinstance(raw_upper, dict):
                for k, v in raw_upper.items():
                    fid = int(k)
                    hint = field_type_map.get(fid, "int")
                    decoded_upper[fid] = decode_iceberg_bound(v, hint)
            elif isinstance(raw_upper, list):
                for item in raw_upper:
                    fid = int(item.get("key", 0))
                    val = item.get("value", b"")
                    hint = field_type_map.get(fid, "int")
                    decoded_upper[fid] = decode_iceberg_bound(val, hint)

            entries.append({
                "status": status,
                "file_path": file_path,
                "record_count": record_count,
                "lower_bounds": decoded_lower,
                "upper_bounds": decoded_upper,
                "null_value_counts": null_counts,
                "value_counts": value_counts,
            })

        return entries

    @staticmethod
    def aggregate_bounds(
        entries: List[Dict[str, Any]],
        field_id_map: Dict[str, int]
    ) -> Tuple[int, Dict[str, Tuple[float, float, int]]]:
        """
        Aggregates bounds across all ADDED data files for specified quasi-identifier columns.
        :param entries: List of parsed manifest entries.
        :param field_id_map: Mapping of column_name -> field_id (e.g. {'age': 1, 'hours_per_week': 2})
        :return: (total_added_records, {col_name: (global_min, global_max, field_id)})
        """
        total_records = 0
        global_bounds: Dict[str, Tuple[float, float, int]] = {}

        for entry in entries:
            # We evaluate newly added files (status 1) or all files in initial snapshot
            status = entry.get("status", STATUS_ADDED)
            if status == STATUS_DELETED:
                continue

            r_count = entry.get("record_count", 0)
            total_records += r_count

            lower_map = entry.get("lower_bounds", {})
            upper_map = entry.get("upper_bounds", {})

            for col_name, fid in field_id_map.items():
                if fid in lower_map and fid in upper_map:
                    low_val = float(lower_map[fid])
                    high_val = float(upper_map[fid])

                    if col_name not in global_bounds:
                        global_bounds[col_name] = (low_val, high_val, fid)
                    else:
                        cur_min, cur_max, _ = global_bounds[col_name]
                        global_bounds[col_name] = (
                            min(cur_min, low_val),
                            max(cur_max, high_val),
                            fid
                        )

        return total_records, global_bounds


class ManifestWriter:
    """
    Helper to create synthetic Iceberg manifest Avro files for testing.
    """

    MANIFEST_ENTRY_SCHEMA = {
        "type": "record",
        "name": "manifest_entry",
        "fields": [
            {"name": "status", "type": "int"},
            {"name": "snapshot_id", "type": ["null", "long"], "default": None},
            {
                "name": "data_file",
                "type": {
                    "type": "record",
                    "name": "data_file",
                    "fields": [
                        {"name": "file_path", "type": "string"},
                        {"name": "file_format", "type": "string"},
                        {"name": "record_count", "type": "long"},
                        {"name": "file_size_in_bytes", "type": "long"},
                        {
                            "name": "lower_bounds",
                            "type": [
                                "null",
                                {
                                    "type": "array",
                                    "items": {
                                        "type": "record",
                                        "name": "k_v_lower",
                                        "fields": [
                                            {"name": "key", "type": "int"},
                                            {"name": "value", "type": "bytes"}
                                        ]
                                    }
                                }
                            ],
                            "default": None
                        },
                        {
                            "name": "upper_bounds",
                            "type": [
                                "null",
                                {
                                    "type": "array",
                                    "items": {
                                        "type": "record",
                                        "name": "k_v_upper",
                                        "fields": [
                                            {"name": "key", "type": "int"},
                                            {"name": "value", "type": "bytes"}
                                        ]
                                    }
                                }
                            ],
                            "default": None
                        }
                    ]
                }
            }
        ]
    }

    MANIFEST_LIST_SCHEMA = {
        "type": "record",
        "name": "manifest_file",
        "fields": [
            {"name": "manifest_path", "type": "string"},
            {"name": "manifest_length", "type": "long"},
            {"name": "partition_spec_id", "type": "int"},
            {"name": "added_snapshot_id", "type": "long"},
            {"name": "added_data_files_count", "type": "int"},
            {"name": "existing_data_files_count", "type": "int"},
            {"name": "deleted_data_files_count", "type": "int"}
        ]
    }

    @staticmethod
    def build_manifest_avro(
        files: List[Dict[str, Any]],
        field_type_map: Optional[Dict[int, str]] = None
    ) -> bytes:
        """
        Creates an Iceberg manifest Avro file bytes.
        :param files: list of dicts with keys: file_path, record_count, lower_bounds (dict), upper_bounds (dict)
        """
        if field_type_map is None:
            field_type_map = {}

        records = []
        for f in files:
            lower_list = []
            for k, v in f.get("lower_bounds", {}).items():
                hint = field_type_map.get(int(k), "int")
                lower_list.append({"key": int(k), "value": encode_iceberg_bound(v, hint)})

            upper_list = []
            for k, v in f.get("upper_bounds", {}).items():
                hint = field_type_map.get(int(k), "int")
                upper_list.append({"key": int(k), "value": encode_iceberg_bound(v, hint)})

            records.append({
                "status": STATUS_ADDED,
                "snapshot_id": 1001,
                "data_file": {
                    "file_path": f.get("file_path", "s3://warehouse/data.parquet"),
                    "file_format": "PARQUET",
                    "record_count": f.get("record_count", 100),
                    "file_size_in_bytes": 10240,
                    "lower_bounds": lower_list,
                    "upper_bounds": upper_list,
                }
            })

        out = io.BytesIO()
        fastavro.writer(out, ManifestWriter.MANIFEST_ENTRY_SCHEMA, records)
        return out.getvalue()

    @staticmethod
    def build_manifest_list_avro(manifest_paths: List[str]) -> bytes:
        """Creates an Iceberg manifest list Avro file bytes."""
        records = []
        for p in manifest_paths:
            records.append({
                "manifest_path": p,
                "manifest_length": 1024,
                "partition_spec_id": 0,
                "added_snapshot_id": 1001,
                "added_data_files_count": 1,
                "existing_data_files_count": 0,
                "deleted_data_files_count": 0
            })
        out = io.BytesIO()
        fastavro.writer(out, ManifestWriter.MANIFEST_LIST_SCHEMA, records)
        return out.getvalue()

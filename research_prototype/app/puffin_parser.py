"""
puffin_parser.py
================
Parser and writer for Apache Iceberg Puffin statistics files containing
Apache DataSketches Theta sketches (type: apache-datasketches-theta-v1).
"""

import json
import struct
import io
from typing import Dict, List, Optional, Any, Tuple
import datasketches


PUFFIN_MAGIC = b"PFA1"


class PuffinBlobMetadata:
    def __init__(
        self,
        blob_type: str,
        fields: List[int],
        snapshot_id: int,
        sequence_number: int,
        offset: int,
        length: int,
        compression_codec: str = "none",
        properties: Optional[Dict[str, str]] = None,
    ):
        self.blob_type = blob_type
        self.fields = fields
        self.snapshot_id = snapshot_id
        self.sequence_number = sequence_number
        self.offset = offset
        self.length = length
        self.compression_codec = compression_codec
        self.properties = properties or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "type": self.blob_type,
            "fields": self.fields,
            "snapshot-id": self.snapshot_id,
            "sequence-number": self.sequence_number,
            "offset": self.offset,
            "length": self.length,
            "compression-codec": self.compression_codec,
            "properties": self.properties,
        }


class PuffinParser:
    """
    Parser for Iceberg Puffin stats files.
    Extracts 1D column Theta blobs and Composite Tuple Sketches.
    """

    @staticmethod
    def parse_puffin_bytes(data: bytes) -> Dict[int, float]:
        """
        Parses Puffin binary data and returns a map of {field_id: estimated_ndv}.
        Maintains backwards compatibility with existing 1D parsers.
        """
        stats = PuffinParser.parse_puffin_full(data)
        return stats.get("field_ndvs", {})

    @staticmethod
    def parse_puffin_full(data: bytes) -> Dict[str, Any]:
        """
        Extracts all statistics including 1D field NDVs, composite joint sketch, and properties.
        """
        if len(data) < 16:
            raise ValueError(f"Data too short for Puffin file (length: {len(data)})")

        if data[:4] != PUFFIN_MAGIC:
            raise ValueError(f"Invalid Puffin magic header: {data[:4]}")

        tail_magic = data[-4:]
        if tail_magic != PUFFIN_MAGIC:
            raise ValueError(f"Invalid Puffin magic trailer: {tail_magic}")

        footer_flags = struct.unpack("<I", data[-8:-4])[0]
        footer_length = struct.unpack("<I", data[-12:-8])[0]

        footer_start = len(data) - 12 - footer_length
        if footer_start < 4:
            raise ValueError(f"Invalid Puffin footer offset: {footer_start}")

        footer_bytes = data[footer_start : footer_start + footer_length]
        footer_json = json.loads(footer_bytes.decode("utf-8"))

        blobs = footer_json.get("blobs", [])
        field_ndvs: Dict[int, float] = {}
        composite_ndv: Optional[float] = None
        composite_sketch_bytes: Optional[bytes] = None

        for blob in blobs:
            blob_type = blob.get("type", "")
            fields = blob.get("fields", [])
            offset = blob.get("offset", 0)
            length = blob.get("length", 0)
            properties = blob.get("properties", {})
            blob_bytes = data[offset : offset + length]

            if "composite" in blob_type.lower():
                composite_sketch_bytes = blob_bytes
                try:
                    sketch = datasketches.compact_theta_sketch.deserialize(blob_bytes)
                    composite_ndv = float(sketch.get_estimate())
                except Exception:
                    if "ndv" in properties:
                        composite_ndv = float(properties["ndv"])
            elif "apache-datasketches-theta-v1" in blob_type or "theta" in blob_type.lower():
                try:
                    sketch = datasketches.compact_theta_sketch.deserialize(blob_bytes)
                    estimate = float(sketch.get_estimate())
                    for f in fields:
                        field_ndvs[f] = estimate
                except Exception as e:
                    if "ndv" in properties:
                        for f in fields:
                            field_ndvs[f] = float(properties["ndv"])

        return {
            "field_ndvs": field_ndvs,
            "composite_ndv": composite_ndv,
            "composite_sketch_bytes": composite_sketch_bytes,
            "properties": footer_json.get("properties", {}),
        }


class PuffinWriter:
    """
    Utility to construct compliant Iceberg Puffin files with 1D and Composite DataSketches Theta blobs.
    """

    @staticmethod
    def build_puffin_file(
        snapshot_id: int,
        field_data: Dict[int, List[Any]],
        sequence_number: int = 1,
        composite_tuples: Optional[List[Tuple[Any, ...]]] = None,
        composite_fields: Optional[List[int]] = None,
    ) -> bytes:
        """
        Creates a Puffin file from raw column values by building Theta sketches,
        optionally including a composite joint tuple sketch.
        """
        body_stream = io.BytesIO()
        body_stream.write(PUFFIN_MAGIC)

        blob_metadata_list: List[PuffinBlobMetadata] = []

        # 1. 1D Theta sketches per column
        for field_id, values in field_data.items():
            update_sketch = datasketches.update_theta_sketch(12)
            for v in values:
                if v is not None:
                    if isinstance(v, (int, float)):
                        update_sketch.update(v)
                    else:
                        update_sketch.update(str(v))

            compact_sketch = update_sketch.compact()
            sketch_bytes = compact_sketch.serialize()

            offset = body_stream.tell()
            length = len(sketch_bytes)
            body_stream.write(sketch_bytes)

            ndv_estimate = str(int(round(compact_sketch.get_estimate())))

            blob_metadata_list.append(
                PuffinBlobMetadata(
                    blob_type="apache-datasketches-theta-v1",
                    fields=[field_id],
                    snapshot_id=snapshot_id,
                    sequence_number=sequence_number,
                    offset=offset,
                    length=length,
                    compression_codec="none",
                    properties={"ndv": ndv_estimate},
                )
            )

        # 2. Composite tuple sketch (Option 2)
        if composite_tuples:
            from app.advanced_drift_algorithm import CompositeTupleSketch
            comp_sketch = CompositeTupleSketch.build_sketch_from_tuples(composite_tuples, log2_k=12)
            comp_bytes = comp_sketch.serialize()
            offset = body_stream.tell()
            length = len(comp_bytes)
            body_stream.write(comp_bytes)
            c_fields = composite_fields or list(field_data.keys())

            blob_metadata_list.append(
                PuffinBlobMetadata(
                    blob_type="apache-datasketches-theta-composite",
                    fields=c_fields,
                    snapshot_id=snapshot_id,
                    sequence_number=sequence_number,
                    offset=offset,
                    length=length,
                    compression_codec="none",
                    properties={"ndv": str(int(round(comp_sketch.get_estimate()))), "type": "joint_composite"},
                )
            )

        # Build footer JSON
        footer_dict = {
            "blobs": [b.to_dict() for b in blob_metadata_list],
            "properties": {
                "created-by": "PrivacyDrift-PuffinWriter"
            }
        }
        footer_bytes = json.dumps(footer_dict).encode("utf-8")
        footer_length = len(footer_bytes)
        footer_flags = 0

        # Write footer JSON, length, flags, trailer magic
        body_stream.write(footer_bytes)
        body_stream.write(struct.pack("<I", footer_length))
        body_stream.write(struct.pack("<I", footer_flags))
        body_stream.write(PUFFIN_MAGIC)

        return body_stream.getvalue()

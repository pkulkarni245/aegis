"""
Unit tests for Puffin stats parsing and DataSketches Theta sketch deserialization.
"""

import pytest
from app.puffin_parser import PuffinWriter, PuffinParser


def test_puffin_theta_sketch_roundtrip():
    # Field 1: 5 distinct ages; Field 2: 3 distinct hours
    raw_data = {
        1: [25, 25, 30, 35, 40, 45, 45, 30],
        2: [40, 40, 40, 50, 35, 40, 50, 35],
    }

    puffin_bytes = PuffinWriter.build_puffin_file(
        snapshot_id=987654321,
        field_data=raw_data
    )

    assert len(puffin_bytes) > 0
    assert puffin_bytes.startswith(b"PFA1")
    assert puffin_bytes.endswith(b"PFA1")

    ndvs = PuffinParser.parse_puffin_bytes(puffin_bytes)
    assert 1 in ndvs
    assert 2 in ndvs
    assert ndvs[1] == 5.0
    assert ndvs[2] == 3.0


def test_puffin_invalid_magic_raises():
    invalid_data = b"NOT_A_PUFFIN_FILE_BYTES_HERE_1234"
    with pytest.raises(ValueError):
        PuffinParser.parse_puffin_bytes(invalid_data)

"""Bootstrap smoke test."""

import aegis
import aegis._core


def test_import_and_version() -> None:
    assert aegis.__version__ == "0.3.0"
    assert aegis._core.version() == "0.3.0"

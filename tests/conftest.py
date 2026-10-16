import base64
import os

import pyarrow as pa
import pytest

os.environ.setdefault(
    "AEGIS_SPOOL_KEY",
    base64.b64encode(b"01234567890123456789012345678901").decode("ascii"),
)
os.environ.setdefault("AEGIS_SPOOL_KEY_ID", "default")


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "external: marks tests requiring external services")
    config.addinivalue_line("markers", "slow: marks tests as slow benchmarks or stress tests")


@pytest.fixture
def test_schema() -> pa.Schema:
    return pa.schema(
        [
            ("age", pa.int64()),
            ("zip", pa.string()),
            ("score", pa.float64()),
        ]
    )

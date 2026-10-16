from __future__ import annotations

import pyarrow as pa
import pytest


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

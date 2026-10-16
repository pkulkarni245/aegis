"""Global test configuration and fixtures for Aegis test suite."""

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "external: marks tests requiring external services")
    config.addinivalue_line("markers", "slow: marks tests as slow benchmarks or stress tests")

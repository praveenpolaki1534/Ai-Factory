"""Shared test configuration (11 §2.1).

Tests are marked by directory: ``tests/unit`` -> ``unit``, ``tests/integration`` ->
``integration``, ``tests/scenarios`` -> ``scenario``. Integration and scenario tests need
``AIFP_TEST_DATABASE_URL`` (aifp_app role) and ``AIFP_TEST_DATABASE_MIGRATION_URL``
(aifp_owner role). Without them they are skipped, unless
``AIFP_REQUIRE_INTEGRATION=1`` (set in CI) turns the skip into a failure.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import SecretStr

from aifp.core.settings import LogFormat, Settings

TESTS_ROOT = Path(__file__).parent
DIRECTORY_MARKERS = {"unit": "unit", "integration": "integration", "scenarios": "scenario"}

# A syntactically valid URL that is never connected to by unit tests.
UNIT_DATABASE_URL = "postgresql+asyncpg://aifp_app:unused@127.0.0.1:1/aifp_unit"
UNIT_SESSION_SECRET = "unit-test-session-secret-0123456789abcdef"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        relative = Path(str(item.path)).relative_to(TESTS_ROOT)
        marker = DIRECTORY_MARKERS.get(relative.parts[0])
        if marker is not None:
            item.add_marker(getattr(pytest.mark, marker))


@pytest.fixture
def unit_settings() -> Settings:
    return Settings(
        database_url=SecretStr(UNIT_DATABASE_URL),
        session_secret=SecretStr(UNIT_SESSION_SECRET),
        log_format=LogFormat.JSON,
        log_level="WARNING",
    )


@pytest.fixture
def integration_urls() -> tuple[str, str]:
    app_url = os.environ.get("AIFP_TEST_DATABASE_URL")
    owner_url = os.environ.get("AIFP_TEST_DATABASE_MIGRATION_URL")
    if not app_url or not owner_url:
        reason = "AIFP_TEST_DATABASE_URL and AIFP_TEST_DATABASE_MIGRATION_URL are not set"
        if os.environ.get("AIFP_REQUIRE_INTEGRATION") == "1":
            pytest.fail(reason)
        pytest.skip(reason)
    return app_url, owner_url


@pytest.fixture(autouse=True)
def _no_search_pause(monkeypatch: pytest.MonkeyPatch) -> None:
    """Web research spaces its searches for a public endpoint's sake; a test double needs none."""
    from aifp.transform import research

    monkeypatch.setattr(research, "SEARCH_PAUSE_S", 0.0)

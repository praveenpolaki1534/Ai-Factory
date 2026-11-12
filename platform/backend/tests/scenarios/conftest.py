"""Scenario suites (11 §6-§7): whole workflows through the public API, asserted on evidence.

They need what the integration tests need (PostgreSQL, git) and reuse those fixtures.
"""

from __future__ import annotations

from tests.integration.conftest import (  # noqa: F401 - fixtures
    clean_database,
    db_urls,
    system_url,
    users,
)
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)
from tests.scenarios.harness import runner  # noqa: F401 - fixture

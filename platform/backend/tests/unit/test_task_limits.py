"""Project settings for the token limits (07 §7.2): the role keys are exactly the roles that run
tasks, and the limits are bounded."""

from __future__ import annotations

from typing import get_args

import pytest
from pydantic import ValidationError

from aifp.api.v1.projects import ProjectSettings, TaskRole
from aifp.orchestrator.plan import PLANNER_ROLES


def test_role_limits_name_the_roles_that_run_tasks() -> None:
    assert get_args(TaskRole) == PLANNER_ROLES


def test_token_limits_are_validated() -> None:
    settings = ProjectSettings.model_validate(
        {"max_tokens_per_task": 250_000, "max_tokens_per_agent_role": {"debugging": 500_000}}
    )
    assert settings.max_tokens_per_agent_role == {"debugging": 500_000}
    for bad in (
        {"max_tokens_per_agent_role": {"orchestrator": 500_000}},  # runs no tasks
        {"max_tokens_per_agent_role": {"backend_dev": 10}},  # below 10,000
        {"max_tokens_per_task": 5_000},
    ):
        with pytest.raises(ValidationError):
            ProjectSettings.model_validate(bad)

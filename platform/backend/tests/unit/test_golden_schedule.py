"""When the nightly golden build is due (aifp.orchestrator.golden), and that its fixed project
starts from the fastapi-react starter kit. The database side is in
tests/integration/test_golden_build.py."""

from __future__ import annotations

from datetime import datetime, timedelta

from aifp.adapters import kits
from aifp.core.settings import Settings
from aifp.orchestrator import golden


def local(hour: int, minute: int = 0) -> datetime:
    """A moment at this local hour today, as an aware datetime."""
    now = datetime.now().astimezone()
    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)


def test_the_build_is_due_once_a_night_from_its_hour() -> None:
    day = local(2).date().isoformat()
    assert golden.due({}, local(2, 5), 2) == day
    assert golden.due({}, local(4, 59), 2) == day  # a worker that was down catches up
    assert golden.due({}, local(1, 59), 2) is None  # not yet
    assert golden.due({}, local(5), 2) is None  # too late: the next night
    assert golden.due({"last_day": day}, local(2, 30), 2) is None  # once a day
    yesterday = (local(2) - timedelta(days=1)).date().isoformat()
    assert golden.due({"last_day": yesterday}, local(3), 2) == day


def test_a_run_whose_outcome_is_not_recorded_is_pending() -> None:
    assert not golden.pending({})
    assert not golden.pending({"runs": [{"status": "passed"}, "noise"]})
    assert golden.pending({"runs": [{"status": "passed"}, {"status": "running"}]})


def test_the_golden_project_builds_three_features_from_the_starter_kit() -> None:
    assert kits.for_stack(golden.TECH_STACK) == kits.FASTAPI_REACT
    for feature in ("Sign-in", "Tasks list", "Board"):
        assert feature in golden.SPEC
    assert "create" in golden.SPEC
    assert "edits" in golden.SPEC


def test_the_golden_build_is_off_by_default() -> None:
    settings = Settings()
    assert settings.golden_build_enabled is False
    assert settings.golden_build_organization is None
    assert 0 <= settings.golden_build_hour <= 23
    assert settings.gate_accessibility_blocking == ["critical"]
    task = golden.schedule_task(settings)
    assert (task.name, task.routine) == ("golden_build", True)

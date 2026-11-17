"""What the quota auto-resume reads from a pause: the reset time and the account's mark."""

from datetime import UTC, datetime

from aifp.agents.session import limit_message
from aifp.orchestrator.quota_resume import account_mark, reset_time


def test_the_reset_time_comes_from_the_session_limit_message() -> None:
    at = datetime(2026, 11, 17, 9, 50, tzinfo=UTC)
    assert reset_time(limit_message("five_hour", int(at.timestamp()))) == at


def test_a_message_without_a_reset_time_has_none() -> None:
    assert reset_time("You have reached your specified API usage limits.") is None
    assert reset_time(limit_message("five_hour", None)) is None
    assert reset_time(None) is None


def test_the_account_mark_hides_the_address_and_ignores_case() -> None:
    mark = account_mark("Dev@Example.test ")
    assert mark == account_mark("dev@example.test")
    assert mark != account_mark("other@example.test")
    assert "@" not in mark
    assert len(mark) == 16

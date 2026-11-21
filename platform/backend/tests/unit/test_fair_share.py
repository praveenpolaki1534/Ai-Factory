"""Fair shares of an organization's running tasks between its runs (P8,
:func:`aifp.orchestrator.scheduler.fair_shares`): max-min fair, work-conserving, ties to the runs
first in line. ``tests/integration/test_orchestrator.py`` runs it through the tick."""

from __future__ import annotations

from uuid import UUID, uuid4

from aifp.orchestrator.scheduler import fair_shares


def runs(n: int) -> list[UUID]:
    return [uuid4() for _ in range(n)]


def test_equal_runs_share_the_slots_equally() -> None:
    a, b = runs(2)
    assert fair_shares(8, {a: 4, b: 4}, [a, b]) == {a: 4, b: 4}
    assert fair_shares(4, {a: 4, b: 4}, [a, b]) == {a: 2, b: 2}
    a, b, c, d, e = runs(5)
    five = dict.fromkeys((a, b, c, d, e), 4)
    shares = fair_shares(8, five, [a, b, c, d, e])
    # Two slots each would be ten: the first three in line get the odd ones.
    assert [shares[r] for r in (a, b, c, d, e)] == [2, 2, 2, 1, 1]
    assert sum(shares.values()) == 8


def test_what_a_small_run_does_not_need_goes_to_the_others() -> None:
    big, small, idle = runs(3)
    shares = fair_shares(8, {big: 4, small: 1, idle: 0}, [small, idle, big])
    assert shares == {big: 4, small: 1, idle: 0}
    big2 = uuid4()
    shares = fair_shares(6, {big: 10, big2: 10, small: 1}, [small, big, big2])
    assert shares == {big: 3, big2: 2, small: 1}  # 6 - 1, then 2.5 each: the odd one in line


def test_no_slots_or_no_demand() -> None:
    a, b = runs(2)
    assert fair_shares(0, {a: 3, b: 3}, [a, b]) == {a: 0, b: 0}
    assert fair_shares(5, {a: 0, b: 0}, [a, b]) == {a: 0, b: 0}
    assert fair_shares(3, {a: 1}, [a]) == {a: 1}  # never more than wanted

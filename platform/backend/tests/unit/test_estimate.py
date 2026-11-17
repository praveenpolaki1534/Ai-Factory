"""Plan-time cost estimate (07 §11.4)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from aifp.orchestrator.estimate import DEFAULTS, PlannedCost, estimate, quartiles


def usd(*values: str) -> list[Decimal]:
    return [Decimal(v) for v in values]


def test_quartiles_interpolate_between_ranks() -> None:
    assert quartiles(usd("1", "2", "3", "4", "5")) == (Decimal(2), Decimal(3), Decimal(4))
    assert quartiles(usd("4", "1", "2", "3")) == (
        Decimal("1.75"),
        Decimal("2.5"),
        Decimal("3.25"),
    )
    assert quartiles(usd("7")) == (Decimal(7), Decimal(7), Decimal(7))
    with pytest.raises(ValueError, match="no values"):
        quartiles([])


def test_without_history_the_defaults_by_complexity_are_summed() -> None:
    result = estimate([PlannedCost("implement_backend", "l"), PlannedCost("scaffold", None)], {})
    low = DEFAULTS["l"][0] + DEFAULTS["m"][0]  # no complexity counts as m
    high = DEFAULTS["l"][2] + DEFAULTS["m"][2]
    assert result == {
        "p25_usd": str(low.quantize(Decimal("0.01"))),
        "p50_usd": str((DEFAULTS["l"][1] + DEFAULTS["m"][1]).quantize(Decimal("0.01"))),
        "p75_usd": str(high.quantize(Decimal("0.01"))),
        "basis": "defaults",
        "tasks": 2,
        "samples": 0,
    }


def test_a_task_type_with_enough_history_uses_its_own() -> None:
    history = {"implement_backend": usd("0.10", "0.20", "0.30", "0.40", "0.50")}
    result = estimate([PlannedCost("implement_backend", "s")] * 2, history)
    assert (result["p25_usd"], result["p50_usd"], result["p75_usd"]) == ("0.40", "0.60", "0.80")
    assert result["basis"] == "history"
    assert result["samples"] == 5


def test_a_type_without_enough_history_falls_back_to_the_organization() -> None:
    history = {
        "implement_backend": usd("1", "1", "1", "1", "1"),
        "generate_docs": usd("0.05"),  # one sample: not enough on its own
    }
    result = estimate(
        [PlannedCost("implement_backend", "m"), PlannedCost("generate_docs", "s")], history
    )
    # The docs task takes the quartiles of all six samples: 0.05 and five ones.
    assert result["basis"] == "history"
    assert result["p50_usd"] == "2.00"
    assert Decimal(result["p25_usd"]) <= Decimal(result["p50_usd"]) <= Decimal(result["p75_usd"])


def test_an_empty_plan_costs_nothing() -> None:
    assert estimate([], {})["p75_usd"] == "0.00"


def test_too_little_history_is_ignored() -> None:
    history = {"implement_backend": usd("9", "9", "9", "9")}  # four samples
    result = estimate([PlannedCost("implement_backend", "s")], history)
    assert result["basis"] == "defaults"
    assert result["p50_usd"] == str(DEFAULTS["s"][1])
    assert result["samples"] == 4


def test_a_run_heads_for_its_spend_plus_its_remaining_tasks() -> None:
    from aifp.orchestrator.estimate import to_completion

    plan = {"p25_usd": "4.00", "p50_usd": "6.00", "p75_usd": "10.00", "tasks": 20}
    # Ten of twenty done for $4: the other ten at the plan's 20, 30 and 50 cents a task.
    assert to_completion(plan, Decimal("4"), completed=10, remaining=10) == {
        "p25_usd": "6.00",
        "p50_usd": "7.00",
        "p75_usd": "9.00",
        "remaining_tasks": 10,
        "basis": "plan",
    }
    # Nothing left: what it spent.
    done = to_completion(plan, Decimal("7.5"), completed=20, remaining=0)
    assert done is not None
    assert (done["p25_usd"], done["p75_usd"]) == ("7.50", "7.50")


def test_without_a_plan_estimate_the_run_average_is_used() -> None:
    from aifp.orchestrator.estimate import to_completion

    heading = to_completion(None, Decimal("3"), completed=6, remaining=4)
    assert heading is not None
    assert (heading["p50_usd"], heading["basis"]) == ("5.00", "run")
    assert to_completion(None, Decimal(0), completed=0, remaining=5) is None
    assert to_completion({"tasks": 0}, Decimal(0), completed=0, remaining=5) is None

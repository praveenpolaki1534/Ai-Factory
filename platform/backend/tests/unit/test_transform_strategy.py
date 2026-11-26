"""What a dossier's strategy sections rest on, with no model (18 T3): the five strategies, the
extraction rule, the tasks a strategy would plan and the rule-of-thumb figures."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.agents import transform, transform_strategy
from aifp.transform import model, strategies
from tests.unit.test_transform import item, pack_of


@pytest.fixture(scope="module")
def laravel() -> dict[str, Any]:
    return pack_of("laravel-mini")


@pytest.fixture(scope="module")
def clinic() -> dict[str, Any]:
    return pack_of("spring-mini")


def test_the_five_strategies_say_whether_the_platform_can_execute_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = strategies.by_id()
    assert list(catalog) == ["direct", "modernization", "business_transformation", "platform",
                             "incremental"]  # fmt: skip
    assert catalog["direct"].executable == "yes"
    assert catalog["direct"].migrate == {
        "strategy": "complete", "preservation": "strict", "ui": {"mode": "same"}}  # fmt: skip
    assert catalog["direct"].builds == ()
    # Each wider strategy builds what the narrower one builds, and more.
    assert set(catalog["modernization"].builds) < set(catalog["business_transformation"].builds)
    assert set(catalog["business_transformation"].builds) < set(catalog["platform"].builds)
    assert catalog["platform"].executable == "partly"
    assert "Separate deployables" in (catalog["platform"].limits or "")
    # Incremental is built in part (18 T7), and says which part is the customer's.
    assert catalog["incremental"].executable == "partly"
    assert catalog["incremental"].migrate["strategy"] == "incremental"
    assert "one shared database" in (catalog["incremental"].limits or "")
    # A platform without it never pretends otherwise.
    monkeypatch.setattr(strategies, "INCREMENTAL_BUILT", False)
    without = strategies.by_id()["incremental"]
    assert without.executable == "no"
    assert "not built on this platform yet" in (without.limits or "")
    assert len(strategies.CRITERIA) == 8


def test_a_module_is_a_service_candidate_only_by_its_data(
    laravel: dict[str, Any], clinic: dict[str, Any]
) -> None:
    blog = {v["name"]: v for v in strategies.extraction(laravel)}
    assert {name: v["verdict"] for name, v in blog.items()} == {
        "Auth": "keep_module", "Post": "keep_module", "Comment": "keep_module"}  # fmt: skip
    assert blog["Auth"]["reasons"] == [
        "it owns no data: it is endpoints over other modules' entities"
    ]
    # A relation in both directions between the same two entities is one tie.
    assert blog["Post"]["ties"] == ["Post - Comment", "Post - User"]
    assert "tied to 2 entities of other modules" in blog["Post"]["reasons"][0]

    verdicts = {v["name"]: v for v in strategies.extraction(clinic)}
    assert verdicts["Doctor"]["verdict"] == "candidate"
    assert verdicts["Doctor"]["ties"] == ["Doctor - Appointment"]
    assert verdicts["Patient"]["verdict"] == "candidate"
    assert verdicts["Appointment"]["verdict"] == "keep_module"
    assert verdicts["Health"]["own_data"] is False
    # Without a detailed model nothing is assessed, so nothing is a candidate.
    assert strategies.extraction(pack_of("fastapi-mini")) == []


def test_the_verdicts_become_items_that_cite_the_data_model(clinic: dict[str, Any]) -> None:
    drafts = {d.key: d for d in transform_strategy.verdict_items(clinic)}
    doctor = drafts["AR-EXT-Doctor"]
    assert doctor.title == "Doctor: could stand alone as a service"
    assert doctor.origin == "deterministic"
    assert model.basis(doctor.evidence) == "code"
    assert "evidence that someone would pay for it" in doctor.body_md
    assert drafts["AR-EXT-Appointment"].title == "Appointment: stays a module"
    assert "It stays a module" in drafts["AR-EXT-Appointment"].body_md


def test_what_a_strategy_would_plan_grows_with_what_it_builds(laravel: dict[str, Any]) -> None:
    size = strategies.size_of(laravel)
    assert size == {"modules": 3, "endpoints": 9, "entities": 3, "screens": 1,
                    "integrations": 1, "jobs": 1, "policies": 2}  # fmt: skip
    assert strategies.size_tier(size) == "S"
    catalog = strategies.by_id()
    by_kind = {"research_finding": ["M"], "process_redesign": ["S"], "opportunity": ["L"]}
    counts = {
        key: len(strategies.strategy_tasks(strategy, size, by_kind))
        for key, strategy in catalog.items()
    }
    assert counts["direct"] < counts["modernization"] < counts["business_transformation"]
    assert counts["business_transformation"] < counts["platform"]
    assert counts["direct"] < counts["incremental"]  # the routing layer and the cut-overs
    # A direct migration builds no improvement, whatever was recommended.
    assert counts["direct"] == len(strategies.strategy_tasks(catalog["direct"], size, {}))
    direct = strategies.migration_tasks(size)
    assert direct.count(("migrate_module", "m")) == 3
    assert direct.count(("generate_tests", "m")) == 4  # one a module, one for the screens
    assert len(strategies.improvement_tasks(["S", "XL"])) == (2 + 2) + (2 + 16)


def test_people_and_hosting_figures_are_ranges_from_the_size(laravel: dict[str, Any]) -> None:
    size = strategies.size_of(laravel)
    days = strategies.effort_days(size)
    manual, review = days["manual_rewrite"], days["review_with_platform"]
    assert manual[0] < manual[1]
    assert review[0] < review[1] < manual[1]
    assert review[1] <= round(manual[1] * strategies.REVIEW_SHARE[1]) + 1
    assert strategies.run_cost(size) == {"tier": "S", "monthly_usd": (40, 150)}
    big = {**size, "endpoints": 400, "entities": 120}
    assert strategies.size_tier(big) == "XL"
    assert strategies.effort_days(big)["manual_rewrite"][0] > manual[1]
    # A stack without a detailed model is sized from the knowledge base's summary.
    assert strategies.size_of(pack_of("fastapi-mini"))["endpoints"] == 6


def test_the_sizes_a_strategy_prices_are_of_what_a_person_has_not_rejected() -> None:
    items = [
        item("RD-001", "research", kind="research_finding", item_class="improvement",
             data={"complexity": "L"}),
        item("RD-002", "research", kind="research_finding", item_class="improvement",
             data={"complexity": "S"}, status="rejected"),
        item("RD-003", "research", kind="research_finding", item_class="future", data={}),
        item("RE-MOD-Post", kind="module"),  # an existing fact is nothing to build
    ]  # fmt: skip
    assert transform_strategy.sizes_by_kind(items) == {"research_finding": ["L", "M"]}
    assert transform_strategy.usd("12.5") == "$12.50"
    assert transform_strategy.usd(1234) == "$1,234.00"


def test_money_and_dates_a_writer_adds_are_recognised() -> None:
    money = transform_strategy._MONEY
    for text in ("about $5,000 a year", "roughly 300 USD", "€40 a seat", "2 000 dollars"):
        assert money.search(text), text
    for text in ("one step less", "3 fewer hand-offs", "tier S"):
        assert not money.search(text), text
    dated = transform_strategy._DATED
    assert dated.search("by 2029")
    assert dated.search("in Q3")
    assert not dated.search("within three to five years")


def test_every_section_of_a_standard_dossier_has_a_writer_but_the_last_two() -> None:
    written = set(transform.WRITERS)
    assert {"architecture", "process", "opportunities", "cost", "strategy", "roadmap"} <= written
    assert transform.available("quick")[:5] == [
        "reverse_engineering", "business_analysis", "architecture", "cost", "strategy"]  # fmt: skip
    assert transform_strategy.strategy_key("business_transformation") == (
        "ST-businesstransformation"
    )
    assert all(model.KEY.match(transform_strategy.strategy_key(s)) for s in strategies.by_id())
    # A recommendation the platform cannot execute has something it can start instead.
    for strategy in strategies.strategies():
        if strategy.executable == "no":
            fallback = transform_strategy.FALLBACK[strategy.id]
            assert strategies.by_id()[fallback].executable == "yes"

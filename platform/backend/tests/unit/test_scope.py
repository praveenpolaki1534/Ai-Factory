"""Product scope: the analyst's proposal, cleaned, and the defaults a person starts from."""

import json
from uuid import uuid4

import pytest

from aifp.agents.scope import parse
from aifp.requirements.scope import Item, defaults, totals


def feature(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "module": "courses",
        "title": "Create a course",
        "story": "As an instructor, I want to create a course so that students can enrol.",
        "description": "A form with title, summary and cover image.",
        "roles": ["Instructor"],
        "acceptance": ["A saved course appears in the catalogue"],
        "tier": "prd",
        "priority": "must",
        "size": "M",
        "rationale": "The PRD asks for course authoring.",
        "sources": [1, 99],
    }
    values.update(overrides)
    return values


def answer(features: list[dict[str, object]], modules: list[dict[str, str]] | None = None) -> str:
    return json.dumps(
        {
            "domain": "Learning management",
            "summary": "An LMS.",
            "roles": [
                {"name": "Instructor", "description": "teaches"},
                {"name": "", "description": ""},
            ],
            "modules": modules or [{"key": "Courses", "name": "Courses", "purpose": "catalogue"}],
            "features": features,
        }
    )


def test_a_proposal_is_cleaned_and_its_sources_become_references() -> None:
    document, chunk = uuid4(), uuid4()
    proposal = parse(
        answer(
            [
                feature(),
                feature(title="create a COURSE"),  # the same feature twice
                feature(title="AI quiz generator", module="ai_studio", tier="extra", sources=[]),
                feature(title="Bad tier", tier="nonsense", size="XL", priority="wont"),
            ]
        ),
        {1: (document, chunk, "Instructors create courses")},
    )
    assert proposal["domain"] == "Learning management"
    assert [r["name"] for r in proposal["roles"]] == ["Instructor"]
    assert [m["key"] for m in proposal["modules"]] == ["courses", "ai_studio"]  # added
    titles = [f["title"] for f in proposal["features"]]
    assert titles == ["Create a course", "AI quiz generator", "Bad tier"]
    first = proposal["features"][0]
    assert first["sources"] == [
        {
            "document_id": str(document),
            "chunk_id": str(chunk),
            "quote": "Instructors create courses",
        }
    ]  # passage 99 was never shown to the model: dropped
    bad = proposal["features"][2]
    assert (bad["tier"], bad["size"], bad["priority"]) == ("standard", "M", "should")


def test_an_answer_without_features_is_refused() -> None:
    with pytest.raises(ValueError, match="no features"):
        parse(json.dumps({"domain": "x"}), {})
    with pytest.raises(ValueError, match="usable"):
        parse(answer([feature(title="  ")]), {})


def test_the_prd_is_selected_and_what_the_platform_adds_is_only_offered() -> None:
    assert defaults("prd", "must") == (True, 1)
    assert defaults("prd", "should") == (True, 1)
    assert defaults("prd", "could") == (True, 2)
    assert defaults("standard", "must") == (False, 2)
    assert defaults("standard", "could") == (False, 3)
    assert defaults("extra", "must") == (False, 3)


def item(size: str, release: int, *, selected: bool = True) -> Item:
    return Item(
        uuid4(), 1, "m", "t", "", "", [], [], "prd", "must", size, "", [], selected, release, None
    )


def test_totals_count_selected_features_per_release() -> None:
    items = [item("S", 1), item("L", 1), item("M", 2), item("L", 2, selected=False)]
    assert totals(items) == {
        "1": {"features": 2, "tasks": 5, "cost_usd": 7.0},
        "2": {"features": 1, "tasks": 2, "cost_usd": 2.5},
    }


def test_the_analyst_plans_releases_but_never_before_the_module() -> None:
    modules = [
        {"key": "auth", "name": "Accounts", "purpose": "sign in", "release": 1},
        {"key": "fees", "name": "Fees", "purpose": "payments", "release": 2},
    ]
    proposal = parse(
        answer(
            [
                feature(module="auth", title="Sign in", release=1),
                feature(module="fees", title="Pay a fee", release=1),  # before its module
                feature(module="fees", title="Refund", release=3),
                feature(module="auth", title="No plan given"),  # no release: defaults apply
            ],
            modules,  # type: ignore[arg-type]
        ),
        {},
    )
    assert [m["release"] for m in proposal["modules"]] == [1, 2]
    assert [(f["title"], f["release"]) for f in proposal["features"]] == [
        ("Sign in", 1),
        ("Pay a fee", 2),
        ("Refund", 3),
        ("No plan given", None),
    ]

"""Product scope: the analyst's proposal, cleaned, and the defaults a person starts from."""

import json
from uuid import uuid4

import pytest

from aifp.agents.scope import (
    FEATURE_RULES,
    OUTLINE_RULES,
    context_items,
    domain_patterns,
    focus_text,
    parse,
    starts_from_kit,
)
from aifp.requirements.scope import Item, capped, defaults, totals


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


def test_a_few_standard_essentials_start_selected_and_the_rest_is_only_offered() -> None:
    assert defaults("standard", "should", essential=True) == (True, 2)
    assert defaults("prd", "could", essential=True) == (True, 2)  # the PRD's rule holds
    assert defaults("extra", "must", essential=True) == (False, 3)
    modules = [
        {"key": "patients", "name": "Patients", "purpose": "records", "release": 1},
        {"key": "billing", "name": "Billing", "purpose": "fees", "release": 2},
    ]
    std = {"tier": "standard", "priority": "should", "release": 3}
    proposal = parse(
        answer(
            [
                feature(module="patients", title="Register a patient", essential=1),  # prd
                feature(module="patients", title="Activity history", essential=2, size="S", **std),
                feature(module="patients", title="Global search", essential=1, size="M", **std),
                feature(module="billing", title="Printable receipt", essential=3, size="M", **std),
                feature(module="billing", title="Payment reminders", essential=4, size="L", **std),
                feature(module="patients", title="CSV export", essential=0, size="S", **std),
                *(
                    feature(module="patients", title=f"Essential {n}", essential=n, size="M", **std)
                    for n in range(5, 10)
                ),
            ],
            modules,  # type: ignore[arg-type]
        ),
        {},
    )
    by_title = {f["title"]: f for f in proposal["features"]}
    # In value order, then proposal order; an L feature and the PRD's own never; at most 12
    # tasks' worth (S 1, M 2): search 2 + history 1 + receipt 2 + four more M = 13 > 12.
    assert [(f["title"], f["essential"]) for f in proposal["features"] if f["essential"]] == [
        ("Activity history", 2),
        ("Global search", 1),
        ("Printable receipt", 3),
        ("Essential 5", 4),
        ("Essential 6", 5),
        ("Essential 7", 6),
    ]
    assert by_title["Payment reminders"]["essential"] == 0
    assert by_title["Register a patient"]["essential"] == 0
    # Built in the module's first release, not the analyst's later one, and saying why.
    assert (by_title["Global search"]["release"], by_title["Printable receipt"]["release"]) == (
        1,
        2,
    )
    assert by_title["Global search"]["rationale"].startswith("Recommended essential 1: ")
    assert by_title["CSV export"]["release"] == 3

    chosen, _ = capped(proposal["features"], proposal["modules"])
    selected = {f["title"]: (sel, rel) for f, sel, rel in chosen}
    assert selected["Global search"] == (True, 1)
    assert selected["Printable receipt"] == (True, 2)
    assert selected["Payment reminders"] == (False, 3)
    assert selected["CSV export"] == (False, 3)
    assert sum(1 for f, sel, _ in chosen if sel and f["tier"] == "standard") == 6


def test_at_most_eight_essentials_start_selected() -> None:
    std = {"tier": "standard", "priority": "could", "size": "S"}
    proposal = parse(
        answer([feature(title=f"Small {n}", essential=n, **std) for n in range(1, 12)]), {}
    )
    kept = [f["title"] for f in proposal["features"] if f["essential"]]
    assert kept == [f"Small {n}" for n in range(1, 9)]


def test_a_feature_s_fields_go_into_its_description_for_the_build() -> None:
    fields = [
        "Full name (text, required, 2-80 characters)",
        "Mobile number (phone, required, 10 digits, +91)",
        "  ",
        *(f"Field {n} (text, optional)" for n in range(40)),
    ]
    proposal = parse(answer([feature(fields=fields), feature(title="List patients")]), {})
    first, second = proposal["features"]
    assert first["description"].startswith("A form with title, summary and cover image.\n\n")
    assert (
        "Fields: Full name (text, required, 2-80 characters); Mobile number (phone"
        in (first["description"])
    )
    assert first["description"].count(";") == 29  # at most 30 fields
    assert second["description"] == "A form with title, summary and cover image."


def test_each_feature_call_is_told_the_essentials_of_its_modules() -> None:
    outline = {
        "domain": "Clinic",
        "essentials": [
            {"module": "Appointments", "title": "Day and week calendar", "why": "daily work"},
            {"module": "patients", "title": "Patient search", "why": "found in seconds"},
            {"module": "nowhere", "title": "Activity history", "why": "who changed what"},
            {"module": "patients", "title": "", "why": "no title: dropped"},
        ],
    }
    modules = [
        {"key": "patients", "name": "Patients", "purpose": "", "release": 2},
        {"key": "appointments", "name": "Appointments", "purpose": "", "release": 1},
    ]
    first = focus_text(outline, modules, ["appointments"])
    assert "1. [appointments] Day and week calendar: daily work" in first
    assert "3. [appointments] Activity history" in first  # unknown module: the first of release 1
    assert "Patient search" not in first
    assert "2. [patients] Patient search: found in seconds" in focus_text(
        outline, modules, ["patients"]
    )
    assert "essentials" not in focus_text({"domain": "Clinic"}, modules, ["patients"])


def test_the_analyst_knows_the_domain_patterns_and_what_the_kit_provides() -> None:
    assert "Appointments, clinic, salon" in domain_patterns()
    for rules in (OUTLINE_RULES, FEATURE_RULES):
        assert "{domains}" not in rules
        assert "Domain patterns" in rules
        assert "day/week slot calendar" in rules
    assert '"fields"' in FEATURE_RULES
    assert '"essential"' in FEATURE_RULES
    assert starts_from_kit({}, {})  # the default stack
    assert starts_from_kit({"backend": {"framework": "FastAPI"}}, None)
    assert not starts_from_kit({}, {"starter_kit": False})
    assert not starts_from_kit({"backend": {"framework": "django"}}, {})
    project = {"name": "Clinic", "description": "Appointments", "kit": True}
    keys = [i.key for i in context_items(project, "", [], rules="r")]
    assert "scope:kit" in keys
    keys = [i.key for i in context_items({**project, "kit": False}, "", [], rules="r")]
    assert "scope:kit" not in keys

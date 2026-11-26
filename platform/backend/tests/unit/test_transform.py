"""The transformation dossier's rules (18 §2, §4): sections, evidence, keys, the facts read
without a model, and the plan of a ``transform`` run. No database and no model."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from aifp.agents import transform
from aifp.analysis import reports
from aifp.analysis.extract import analyse
from aifp.knowledge import service as knowledge_service
from aifp.llm.policies import shipped_platform_rules
from aifp.orchestrator import plan as plans
from aifp.transform import facts, model, render, store
from aifp.transform.model import Allowed, Draft

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def pack_of(name: str) -> dict[str, Any]:
    root = FIXTURES / name
    listing = [
        (p.relative_to(root).as_posix(), p.stat().st_size) for p in root.rglob("*") if p.is_file()
    ]
    knowledge = knowledge_service.scan(root, listing, [], name, "abc1234", "2026-11-26T00:00:00Z")
    analysis = analyse(root)
    analysis["reports"] = reports.build(root, analysis, []) if analysis.get("app_model") else {}
    return facts.pack(analysis, knowledge, listing, commit="abc1234", project=name)


@pytest.fixture(scope="module")
def laravel() -> dict[str, Any]:
    return pack_of("laravel-mini")


def item(key: str, section: str = "reverse_engineering", **values: Any) -> store.Item:
    now = datetime.now(UTC)
    fields: dict[str, Any] = {
        "id": uuid4(), "dossier_id": uuid4(), "key": key, "revision": 1, "is_current": True,
        "section": section, "kind": "module", "item_class": "existing", "title": key,
        "body_md": "", "data": {}, "evidence": [], "confidence": None, "origin": "model",
        "status": "proposed", "stale": False, "depends_on": [], "position": 0, "note": None,
        "edited_by": None, "decided_by": None, "decided_at": None, "created_at": now,
        "updated_at": now,
    }  # fmt: skip
    return store.Item(**{**fields, **values})


# --- sections ----------------------------------------------------------------------------------


def test_a_quick_dossier_leaves_out_research_and_the_prototype() -> None:
    quick = [s.key for s in model.sections_for("quick")]
    assert quick == ["reverse_engineering", "business_analysis", "architecture", "cost",
                     "strategy", "requirements"]  # fmt: skip
    assert [s.key for s in model.sections_for("deep")] == list(model.ORDER)
    assert [s.key for s in model.sections_for("standard", ["cost", "research"])] == [
        "research", "cost"]  # fmt: skip


def test_every_section_reads_only_sections_written_before_it() -> None:
    for position, section in enumerate(model.SECTIONS):
        assert set(section.reads) <= set(model.ORDER[:position]), section.key
        assert len(section.prefix) == 2


def test_what_is_written_from_a_section_follows_it_through_other_sections() -> None:
    every = list(model.ORDER)
    assert model.dependants("business_analysis", every) == [
        "research", "architecture", "process", "opportunities", "cost", "strategy", "roadmap",
        "requirements", "prototype",
    ]  # fmt: skip
    assert model.dependants("roadmap", every) == ["requirements", "prototype"]
    assert model.dependants("prototype", every) == []
    # Only among the sections the dossier has.
    assert model.dependants("reverse_engineering", ["reverse_engineering", "business_analysis"]) \
        == ["business_analysis"]  # fmt: skip


# --- evidence ----------------------------------------------------------------------------------


def test_a_citation_must_point_into_what_the_writer_was_shown() -> None:
    allowed = Allowed(
        files={"app/Post.php": 40, "routes/api.php": 0},
        refs=frozenset({"routes/api.php:14"}),
        sources={"S1": {"url": "https://example.com/a", "title": "A", "quote": "q",
                        "retrieved_at": "2026-11-26T10:00:00Z"}},
        client=frozenset({"context:budget"}),
    )  # fmt: skip
    kept, dropped = model.clean_evidence(
        [
            {"class": "code", "ref": "app/Post.php:10-12"},
            {"class": "code", "ref": "app/Post.php:39-41"},  # past the end of the file
            {"class": "code", "ref": "app/Missing.php:3"},  # not in the commit
            {"class": "code", "ref": "routes/api.php:14"},  # lines not seen, but a shown ref
            {"class": "code", "ref": "routes/api.php:99"},  # lines not seen and made up
            {"class": "web", "ref": "S1", "url": "https://evil.example/x", "title": "Forged"},
            {"class": "web", "ref": "S9"},
            {"class": "client", "ref": "context:budget"},
            {"class": "client", "ref": "context:timeline"},  # the client did not state it
            {"class": "assumption", "ref": "teams of this size release monthly"},
            {"class": "code", "ref": "app/Post.php:10-12"},  # a duplicate
            {"class": "hearsay", "ref": "x"},
        ],
        allowed,
    )
    assert [(e["class"], e["ref"]) for e in kept] == [
        ("code", "app/Post.php:10-12"),
        ("code", "routes/api.php:14"),
        ("code", "routes/api.php"),  # the file is real; the invented line is not kept
        ("web", "S1"),
        ("client", "context:budget"),
        ("assumption", "teams of this size release monthly"),
    ]
    # A web entry's URL and title are the fetched source's, never the model's.
    web = next(e for e in kept if e["class"] == "web")
    assert (web["url"], web["title"]) == ("https://example.com/a", "A")
    assert dropped == ["code:app/Post.php:39-41", "code:app/Missing.php:3", "web:S9",
                       "client:context:timeline", "hearsay:x"]  # fmt: skip


def test_the_basis_is_the_strongest_class_and_nothing_is_an_assumption() -> None:
    assert model.basis([{"class": "assumption"}, {"class": "web"}, {"class": "client"}]) == "web"
    assert model.basis([{"class": "client"}, {"class": "code"}]) == "code"
    assert model.basis([]) == "assumption"
    assert model.is_verified([{"class": "runtime", "ref": "GC-1"}])
    assert not model.is_verified([{"class": "web", "ref": "S1"}])
    assert model.ensure_basis([]) == [{"class": "assumption", "ref": "stated without evidence"}]


def test_a_figure_without_a_source_or_the_clients_word_is_an_assumption() -> None:
    data = {"pricing": "$49 a month", "target_customers": "clinics", "market_size": ""}
    assert model.unsupported_figures(data, [{"class": "code", "ref": "a.py:1"}]) == ["pricing"]
    assert model.unsupported_figures(data, [{"class": "web", "ref": "S1"}]) == []
    assert model.unsupported_figures(data, [{"class": "client", "ref": "context:budget"}]) == []


def test_keys_are_stable_by_title_and_never_reused() -> None:
    current = [item("RE-BR-001", title="Slugs are unique"), item("RE-BR-002", title="A  Limit")]
    taken = {"RE-BR-001", "RE-BR-002", "RE-BR-003"}  # 003 was withdrawn earlier
    keys = transform.assign_keys(
        "RE-BR", ["a limit", "A new rule", "Slugs are unique", "a limit"], current, taken
    )
    assert keys == ["RE-BR-002", "RE-BR-004", "RE-BR-001", "RE-BR-005"]
    assert {"RE-BR-004", "RE-BR-005"} <= taken
    assert model.slug_key("RE", "MOD", "Post & Comments!") == "RE-MOD-PostComments"
    assert all(model.KEY.match(k) for k in [*keys, "RE-MOD-Post", "RE-PURPOSE"])
    assert not model.KEY.match("re-1")


def test_an_item_without_evidence_inherits_it_from_what_it_builds_on() -> None:
    upstream = [
        item("RE-POL-update", evidence=[{"class": "code", "ref": "app/Policy.php:10-12"}]),
        item("RE-GUESS", evidence=[{"class": "assumption", "ref": "likely"}]),
    ]
    notes: list[str] = []
    drafts = transform.finish_drafts(
        [
            Draft("BA-REQ-001", "requirement", "Only the author edits a post",
                  depends_on=["RE-POL-update", "RE-NOPE"], confidence=1.7),
            Draft("BA-REQ-002", "requirement", "Posts are moderated", depends_on=["RE-GUESS"],
                  evidence=[{"class": "code", "ref": "app/Invented.php:4"}]),
            Draft("OP-001", "opportunity", "Sell the digest", data={"pricing": "$9"},
                  evidence=[{"class": "assumption", "ref": "no demand data"}]),
        ],
        Allowed(files={"app/Policy.php": 30}),
        upstream,
        notes,
    )  # fmt: skip
    first, second, third = drafts
    assert first.depends_on == ["RE-POL-update"]  # an unknown key is not a dependency
    assert first.evidence == [{"class": "code", "ref": "app/Policy.php:10-12",
                               "via": "RE-POL-update"}]  # fmt: skip
    assert first.confidence == 1.0
    # Nothing verified to inherit, and its own citation was invented: an assumption, said so.
    assert second.evidence == [{"class": "assumption", "ref": "stated without evidence"}]
    assert notes == ["BA-REQ-002: 1 citations removed (not among what was shown): "
                     "code:app/Invented.php:4"]  # fmt: skip
    assert third.data["assumed_figures"] == ["pricing"]


def test_a_rule_that_contradicts_what_the_platform_read_is_found() -> None:
    endpoints = {
        "EP-post-store": {"auth": {"required": True}},
        "EP-post-index": {"auth": {"required": False}},
    }
    wrong = {"applies_to": ["EP-post-store", "EP-unknown"], "requires_sign_in": False}
    assert transform.auth_conflicts(wrong, endpoints) == ["EP-post-store needs sign-in in the code"]
    assert transform.auth_conflicts({**wrong, "requires_sign_in": True}, endpoints) == []
    assert transform.auth_conflicts({**wrong, "requires_sign_in": None}, endpoints) == []


# --- the facts ---------------------------------------------------------------------------------


def test_the_reverse_engineering_facts_of_the_laravel_fixture(laravel: dict[str, Any]) -> None:
    drafts = facts.reverse_engineering_items(laravel)
    by_key = {d.key: d for d in drafts}
    assert len(by_key) == len(drafts)  # unique keys
    assert all(model.KEY.match(k) for k in by_key)
    assert {"RE-APP-overview", "RE-MOD-Auth", "RE-MOD-Post", "RE-MOD-Comment",
            "RE-ACCESS-summary", "RE-POL-postupdate", "RE-POL-postdelete",
            "RE-VAL-storepostrequest", "RE-DATA-model", "RE-INT-mail", "RE-JOBS-background",
            "RE-REV-signals"} <= set(by_key)  # fmt: skip
    assert all(d.origin == "deterministic" for d in drafts)
    # Every code citation points into the commit.
    for draft in drafts:
        for entry in draft.evidence:
            if entry["class"] == "code":
                assert entry["ref"].split(":", 1)[0] in laravel["files"], (draft.key, entry)
    policy = by_key["RE-POL-postupdate"]
    assert policy.title == "Who may update a Post"
    assert "$post->user_id" in policy.body_md
    assert policy.data["rule_kind"] == "authorization"
    assert model.basis(policy.evidence) == "code"
    assert "| Create a post | signed-in user | POST /api/posts |" in by_key["RE-MOD-Post"].body_md
    # No revenue model is in this code, and the report says so instead of guessing one.
    revenue = by_key["RE-REV-signals"]
    assert revenue.title == "No revenue model is visible in the code"
    assert model.basis(revenue.evidence) == "assumption"


def test_revenue_signals_are_names_in_the_code_only() -> None:
    pack = {
        "files": {"app/Models/Invoice.php": 10},
        "app_model": {
            "integrations": [{"id": "INT-stripe", "name": "Stripe", "kind": "payments",
                              "provenance": {"source_refs": [".env.example:3"]}}],
            "entities": [{"id": "ENT-invoice", "name": "Invoice",
                          "provenance": {"source_refs": ["app/Models/Invoice.php:5"]}},
                         {"id": "ENT-post", "name": "Post"}],
            "endpoints": [{"id": "EP-1", "path": "/api/checkout"}, {"id": "EP-2", "path": "/x"}],
        },
    }  # fmt: skip
    found = facts.revenue_signals(pack)
    assert found["payments"] == ["Stripe"]
    assert found["entities"] == ["Invoice"]
    assert found["endpoints"] == ["/api/checkout"]


def test_a_stack_without_a_detailed_model_still_gets_a_report() -> None:
    drafts = facts.reverse_engineering_items(pack_of("fastapi-mini"))
    keys = [d.key for d in drafts]
    assert keys[0] == "RE-APP-overview"
    assert "RE-IDX-endpoints" in keys
    assert "no detailed model" in drafts[0].body_md


def test_the_files_shown_to_a_model_are_the_ones_the_facts_point_into(
    laravel: dict[str, Any],
) -> None:
    plan = facts.excerpt_plan(laravel)
    assert plan[0] == "app/Http/Controllers/PostController.php"
    assert "app/Policies/PostPolicy.php" in plan
    assert not [p for p in plan if p.startswith("tests/") or p.endswith((".json", ".md"))]
    body, lines = facts.numbered("a\nb\nc\n")
    assert (body, lines) == ("1: a\n2: b\n3: c", 3)
    cut, total = facts.numbered("\n".join(f"line {n}" for n in range(1, 400)), max_chars=200)
    assert total == 399
    assert cut.splitlines()[-1].startswith("[lines ")
    brief = facts.context_text(laravel, max_chars=4000)
    assert brief.startswith("# Project overview") or brief.startswith("# ")
    assert len(brief) <= 4500  # the limit, plus one short marker per document left out


# --- the plan of a transform run ---------------------------------------------------------------


def test_task_keys_name_their_section() -> None:
    for section in model.ORDER:
        assert transform.section_of(transform.task_key(section)) == section
    assert transform.section_of("implement-posts") is None
    assert transform.section_of("tx-nothing") is None


def test_the_plan_orders_sections_by_what_they_read() -> None:
    available = transform.available("deep")
    assert available[:2] == ["reverse_engineering", "business_analysis"]
    graph = transform.graph(available)
    validated = plans.validate(graph)
    by_key = {t.key: t for t in validated.tasks}
    assert by_key["tx-business-analysis"].depends_on == ("tx-reverse-engineering",)
    assert by_key["tx-reverse-engineering"].role == "migration"
    assert all(not t.gates and not t.owned_paths for t in validated.tasks)
    # The final checkpoint has no gates: nothing is built, tagged or merged.
    assert [(c.name, c.gates) for c in validated.checkpoints] == [("final", ())]


def test_writing_a_section_again_writes_everything_written_from_it() -> None:
    every = transform.available("deep")
    assert transform.sections_to_write("deep", None) == every
    again = transform.sections_to_write("deep", ["business_analysis"])
    assert again[0] == "business_analysis"
    assert "reverse_engineering" not in again
    assert again == [s for s in every if s == "business_analysis"
                     or s in model.dependants("business_analysis", every)]  # fmt: skip
    assert transform.sections_to_write("quick", ["prototype"]) == []


def test_only_the_platform_plans_dossier_tasks() -> None:
    assert not plans.PLATFORM_TASK_TYPES & set(plans.MODEL_TASK_ROLES)
    assert not plans.PLATFORM_ROLES & set(plans.MODEL_PLANNER_ROLES)
    assert {s.task_type for s in model.SECTIONS} == plans.PLATFORM_TASK_TYPES
    for section in model.SECTIONS:
        assert section.role in plans.TASK_ROLES[section.task_type]


def test_every_section_has_a_shipped_route() -> None:
    table = shipped_platform_rules().table
    for section in model.SECTIONS:
        route = table[section.task_type]  # type: ignore[index]
        assert route.role == section.role or section.key == "roadmap"
    assert table["strategy"].tier == "t3_reasoning"  # type: ignore[index]
    assert table["cost_model"].tier == "t1_light"  # type: ignore[index]


# --- what a writer and a person read ------------------------------------------------------------


def test_a_writer_is_not_given_what_a_person_rejected() -> None:
    items = [
        item("RE-BR-001", title="Slugs are unique", body_md="Two posts never share a slug.",
             evidence=[{"class": "code", "ref": "a.php:3"}], status="approved"),
        item("RE-BR-002", title="Posts expire", status="rejected"),
        item("RE-BR-003", title="Drafts are private", origin="person",
             evidence=[{"class": "client", "ref": "edit:RE-BR-003"}]),
        item("BA-Q-001", section="business_analysis", kind="question", title="Who approves?",
             data={"answer": "The editor"}),
    ]  # fmt: skip
    brief = render.brief(items)
    assert "RE-BR-002" not in brief
    assert "- RE-BR-001 [module; approved; verified in the code] Slugs are unique" in brief
    assert "the client's own wording" in brief
    assert "Answer from the client: The editor" in brief


def test_the_document_spells_out_what_each_item_rests_on() -> None:
    listed = [
        item("OP-001", section="opportunities", kind="opportunity", item_class="future",
             title="Sell the digest as an API", data={"pricing": "$9 a month"},
             evidence=[{"class": "assumption", "ref": "no demand data"}], stale=True),
        item("RD-001", section="research", title="Competitors bundle digests",
             evidence=[{"class": "web", "ref": "S1", "url": "https://example.com/r",
                        "title": "Report", "quote": "bundled since 2025",
                        "retrieved_at": "2026-11-26T10:00:00Z"}]),
    ]  # fmt: skip
    text = render.item_markdown(listed[0])
    assert "_Optional future · Proposed · Basis: assumption · Stale" in text
    assert "Figures here are assumptions, not sourced: pricing." in text
    sourced = render.item_markdown(listed[1])
    assert "- Source: [Report](https://example.com/r), read 2026-11-26" in sourced
    assert '> "bundled since 2025"' in sourced


def test_the_difference_between_two_versions_is_by_key() -> None:
    before = [item("RE-1", title="A"), item("RE-2", title="B"), item("BA-1", "business_analysis")]
    after = [
        item("RE-1", title="A", status="approved"),
        item("BA-1", "business_analysis", data={"x": 1}),
        item("BA-2", "business_analysis", title="New"),
    ]
    changes = store.diff(before, after)
    assert [e["key"] for e in changes["added"]] == ["BA-2"]
    assert [e["key"] for e in changes["removed"]] == ["RE-2"]
    assert [(e["key"], e["fields"]) for e in changes["changed"]] == [
        ("RE-1", ["status"]), ("BA-1", ["data"])]  # fmt: skip
    assert changes["changed"][0]["before"] == {"status": "proposed"}
    counted = store.counts(after)
    assert counted["total"] == 3
    assert counted["by_status"] == {"approved": 1, "proposed": 2}
    assert counted["by_basis"] == {"assumption": 3}

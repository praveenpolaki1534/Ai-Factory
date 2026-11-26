"""An incremental migration (15 §10, 18 T7): the cut-over order, the generated routing layer,
the runbook, and a plan that moves one module at a time with a checkpoint after each."""

from __future__ import annotations

import json
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.planner import role_scopes
from aifp.analysis.extract import analyse
from aifp.gates import equivalence
from aifp.migration import compat, incremental, plan
from aifp.orchestrator.plan import validate

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def model_of(fixture: str) -> tuple[dict[str, Any], str]:
    result = analyse(FIXTURES / fixture)
    return result["app_model"], str(result["stack"])


def test_modules_move_lowest_risk_first_and_sign_in_last() -> None:
    laravel, _ = model_of("laravel-mini")
    order = incremental.cutover_order(laravel)
    assert [(e["order"], e["key"]) for e in order] == [(1, "comment"), (2, "post"), (3, "auth")]
    assert order[-1]["reason"].startswith("sign-in: every other module depends on it")
    assert order[0]["checkpoint"] == "cutover-comment"
    assert {"id": "EP-post-store", "method": "POST", "path": "/api/posts"} in order[1]["routes"]
    # A module that only reads goes before the ones that write.
    dotnet, _ = model_of("dotnet-mini")
    moved = incremental.cutover_order(dotnet)
    assert moved[0]["key"] == "health"
    assert (moved[0]["read_only"], moved[0]["reason"]) == (
        True, "reads only: switching it back loses nothing")  # fmt: skip
    assert all(not e["read_only"] for e in moved[1:])
    # A checkpoint replays the module's cases and those of every module moved before it.
    assert incremental.modules_through(laravel, "post") == ["comment", "post"]
    assert incremental.modules_through(laravel, "nowhere") == []
    assert incremental.module_of_checkpoint("cutover-post") == "post"
    assert incremental.module_of_checkpoint("final") is None
    assert incremental.module_of_checkpoint(None) is None


def test_the_routing_layer_sends_everything_to_the_source_until_a_module_is_switched() -> None:
    model, _ = model_of("laravel-mini")
    documents = incremental.routing_documents(model, "Laravel")
    assert sorted(documents) == [
        "docs/migration/routing/CUTOVER_RUNBOOK.md",
        "docs/migration/routing/nginx.conf",
        "docs/migration/routing/routes.json",
    ]
    table = json.loads(documents[incremental.ROUTES_FILE])
    assert [m["upstream"] for m in table["modules"]] == ["source", "source", "source"]
    assert table["default_upstream"] == "source"
    first = documents[incremental.NGINX_FILE]
    assert "target_app;" not in first.split("server {", 1)[1]  # nothing goes to the target yet
    assert "location ~ ^/api/posts/[^/]+/comments/?$ {" in first
    assert first.rstrip().endswith("}")

    # Switching a module is one field of routes.json; the configuration follows from it.
    after = incremental.render_nginx(incremental.switched(table, ["post"]))
    assert "# Post (post): target" in after
    assert "if ($request_method ~ ^(GET|POST)$) { set $upstream_post__api_posts target_app; }" in (
        after
    )
    # Only the migrated methods of a path move; the comment module still goes to the source.
    comment = after.split("# Comment (comment): source", 1)[1].split("# Post", 1)[0]
    assert "proxy_pass http://source_app;" in comment
    assert "target_app" not in comment
    # Switching back is the same operation.
    assert incremental.render_nginx(incremental.switched(table, [])) == first


def test_the_runbook_says_what_is_checked_here_and_what_is_the_customers() -> None:
    model, _ = model_of("laravel-mini")
    text = incremental.runbook(model, "Laravel")
    assert "### 1. Comment (`comment`)" in text
    assert "### 3. Auth (`auth`)" in text
    assert "- `POST /api/posts/{post}/comments`" in text
    assert "- [ ] The platform's cut-over checkpoint `cutover-post` passed" in text
    assert "- [ ] The route was switched back once on purpose" in text
    assert "they do not prove the two applications share one" in text
    assert text.count("- [ ] ") == 3 * len(incremental.CHECKLIST)


@pytest.mark.parametrize(
    "fixture", ["laravel-mini", "dotnet-mini", "express-mini", "flask-mini", "spring-mini"]
)
def test_an_incremental_plan_moves_one_module_at_a_time(fixture: str) -> None:
    model, stack = model_of(fixture)
    matrix = compat.classify(model, stack)
    assert matrix is not None
    specs = plan.requirements(model, matrix)
    keys = {s.element_id: f"REQ-{n:04d}" for n, s in enumerate(specs, 1)}
    order = incremental.cutover_order(model)
    raw = plan.build(model, matrix, keys, source_stack=stack, cutover=order)
    validated = validate(raw, reviews=True, write_scopes=role_scopes())
    by_key = {t.key: t for t in validated.tasks}
    moved = [e["key"] for e in order]

    # A checkpoint per module, in cut-over order, then the final one with every gate.
    names = [c.name for c in validated.checkpoints]
    assert names == [f"cutover-{k}" for k in moved] + ["final"]
    for checkpoint in validated.checkpoints[:-1]:
        key = checkpoint.name.removeprefix("cutover-")
        assert checkpoint.after == (f"tests-{key}",)
        assert checkpoint.gates == plan.CUTOVER_GATES
    assert set(validated.checkpoints[-1].gates) >= set(plan.FINAL_GATES)

    # Each module starts after the one before it is tested.
    assert "tests-" not in " ".join(by_key[f"migrate-{moved[0]}"].depends_on)
    for before, key in pairwise(moved):
        assert f"tests-{before}" in by_key[f"migrate-{key}"].depends_on
    # A module must answer as soon as it is written: the scaffold mounts routers as they appear.
    assert "This is an incremental migration" in by_key["target-scaffold"].spec

    # A complete migration is unchanged: no cut-over checkpoint, no chain, no such instruction.
    whole = validate(
        plan.build(model, matrix, keys, source_stack=stack),
        reviews=True, write_scopes=role_scopes(),
    )  # fmt: skip
    assert [c.name for c in whole.checkpoints] == ["final"]
    plain = {t.key: t for t in whole.tasks}
    assert "This is an incremental migration" not in plain["target-scaffold"].spec
    assert all("tests-" not in " ".join(plain[f"migrate-{k}"].depends_on) for k in moved)


def test_a_cut_over_checkpoint_replays_only_the_modules_moved_so_far() -> None:
    cases = [{"case_id": "a", "module": "comment"}, {"case_id": "b", "module": "post"},
             {"case_id": "c", "module": "auth"}, {"case_id": "d", "module": None}]  # fmt: skip
    kept = equivalence.for_cutover(cases, ["comment", "post"])
    assert [c["case_id"] for c in kept] == ["a", "b"]
    assert equivalence.for_cutover(cases, []) == []

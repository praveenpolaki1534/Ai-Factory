"""The migration plan (15 §5.4): built from the AppModel and its matrix, it validates with the
platform's rules and every requirement has a task that implements it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.planner import role_scopes
from aifp.analysis.extract import analyse
from aifp.migration import compat, plan
from aifp.orchestrator.plan import validate

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def built(fixture: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, str], Any, str]:
    result = analyse(FIXTURES / fixture)
    model, stack = result["app_model"], str(result["stack"])
    matrix = compat.classify(model, stack)
    assert matrix is not None
    specs = plan.requirements(model, matrix)
    keys = {s.element_id: f"REQ-{n:04d}" for n, s in enumerate(specs, 1)}
    raw = plan.build(model, matrix, keys, source_stack=stack)
    validated = validate(raw, reviews=True, write_scopes=role_scopes())
    return model, matrix, keys, validated, stack


@pytest.mark.parametrize("fixture", ["laravel-mini", "dotnet-mini"])
def test_every_requirement_has_a_task_and_the_plan_validates(fixture: str) -> None:
    model, _, keys, validated, _ = built(fixture)
    claimed = {k for t in validated.tasks for k in t.requirements}
    assert set(keys.values()) <= claimed
    by_key = {t.key: t for t in validated.tasks}
    for module in model["modules"]:
        key = plan.module_key(module)
        assert f"migrate-{key}" in by_key
        assert by_key[f"migrate-{key}"].role == "migration"
        assert f"tests-{key}" in by_key
        assert f"review-migrate-{key}" in by_key  # migrated modules are reviewed (V9)
    [final] = [c for c in validated.checkpoints if c.name == "final"]
    assert set(final.gates) == set(plan.FINAL_GATES)
    assert {"requirements_coverage", "equivalence"} <= set(final.gates)
    assert "api_contract" in by_key["frontend-integrate"].gates
    # Each module's migration and tests know the golden cases the final gate replays.
    for module in model["modules"]:
        key = plan.module_key(module)
        assert "golden_cases.jsonl" in by_key[f"migrate-{key}"].spec
        assert "golden_cases.jsonl" in by_key[f"tests-{key}"].spec
    # The final checks read the target's routes from its OpenAPI document: it stays published.
    assert "/openapi.json" in by_key["target-scaffold"].spec
    # Nothing writes into the source application.
    assert not any(p.startswith("source/") for t in validated.tasks for p in t.owned_paths)


def test_laravel_requirements_name_their_element_and_source() -> None:
    model, matrix, keys, validated, stack = built("laravel-mini")
    specs = {s.element_id: s for s in plan.requirements(model, matrix)}
    store = specs["EP-post-store"]
    assert store.title == "Create a post (POST /api/posts)"
    assert store.priority == "must"
    assert store.module_key == "post"
    assert store.source_refs[0]["ref"] == "source/routes/api.php:14"
    assert "Validation: SCH-store-post-request." in store.description
    update = specs["EP-post-update"]
    assert "Authorization: $user->id === $post->user_id || $user->is_admin" in update.description
    assert specs["POL-post-update"].title == "Authorization: update on post"
    assert "existing bcrypt password hashes keep working" in specs["AUTH-sanctum"].description
    assert specs["JOB-send-post-digest"].priority == "should"
    by_key = {t.key: t for t in validated.tasks}
    assert keys["EP-post-store"] in by_key["migrate-post"].requirements
    assert keys["EP-post-store"] in by_key["tests-post"].requirements
    assert keys["POL-post-update"] in by_key["auth"].requirements
    scaffold = by_key["target-scaffold"].spec
    assert '{"message": "..."} for 401, 403 and 404' in scaffold
    assert "422" in scaffold
    assert "jobs" in by_key
    assert stack == "laravel"


def test_dotnet_plan_keeps_identity_and_problem_details() -> None:
    _, _, keys, validated, _ = built("dotnet-mini")
    by_key = {t.key: t for t in validated.tasks}
    assert "ProblemDetails" in by_key["target-scaffold"].spec
    assert keys["AUTH-identity"] in by_key["auth"].requirements
    assert "jobs" not in by_key  # the application has no background job
    assert "screens-health" not in by_key  # a health check is not a screen


def test_the_documents_slice_each_module() -> None:
    model, matrix, _, _, stack = built("laravel-mini")
    files = plan.documents(model, matrix, stack)
    assert {"docs/migration/README.md", "docs/migration/app-model.json",
            "docs/migration/compatibility.json"} <= set(files)  # fmt: skip
    post = json.loads(files["docs/migration/modules/post.json"])
    assert {e["id"] for e in post["endpoints"]} == {
        "EP-post-index", "EP-post-show", "EP-post-store", "EP-post-update", "EP-post-destroy",
    }  # fmt: skip
    assert [s["name"] for s in post["schemas"]] == ["StorePostRequest"]
    assert {p["id"] for p in post["policies"]} == {"POL-post-update", "POL-post-delete"}
    rules = {r["rule_id"] for r in post["mapping"]}
    assert {"LV-EP-ROUTE", "LV-EP-BOUND", "LV-FLD-SOFT-DELETE", "LV-POL-POLICY"} <= rules
    assert "source/" in files["docs/migration/README.md"]

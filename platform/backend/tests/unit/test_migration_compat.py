"""Compatibility mapping (15 §5.3): the catalogues classify every AppModel element of the
fixtures, with the rules 15 §7.1 and §7.3 name for each construct."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aifp.analysis.extract import analyse
from aifp.migration import compat
from aifp.migration.compat import CatalogueError, catalogue, classify

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def matrix(fixture: str) -> dict[str, Any]:
    result = analyse(FIXTURES / fixture)
    found = classify(result["app_model"], result["stack"])
    assert found is not None
    return found


def rows(found: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in found["rows"]}


def test_laravel_mini_is_classified_completely() -> None:
    found = matrix("laravel-mini")
    assert found["pair"] == "laravel->fastapi"
    assert found["summary"]["complete"] is True
    assert found["summary"]["unclassified"] == []
    by = rows(found)
    assert by["GET /api/posts"]["rule_id"] == "LV-EP-ROUTE"
    assert by["PUT /api/posts/{post}"]["rule_id"] == "LV-EP-BOUND"  # route model binding
    assert by["POST /login"]["rule_id"] == "LV-EP-WEB"  # a web route becomes JSON + a screen
    assert (by["User.password"]["rule_id"], by["User.password"]["risk"]) == (
        "LV-FLD-PASSWORD",
        "high",
    )
    assert by["Post.deleted_at"]["rule_id"] == "LV-FLD-SOFT-DELETE"
    assert by["AUTH-sanctum"]["rule_id"] == "LV-AUTH-SANCTUM"
    assert by["SendPostDigest"]["rule_id"] == "LV-JOB-SCHEDULE"
    assert by["sessions"]["rule_id"] == "LV-FW-SESSIONS"
    assert by["password_reset_tokens"]["rule_id"] == "LV-FW-RESETS"
    assert by["update"]["mapping_status"] == "direct"  # the post policy
    assert by["DB_PASSWORD"]["rule_id"] == "LV-CFG-SECRET"
    statuses = {r["mapping_status"] for r in found["rows"]}
    assert statuses <= {"direct", "adapted"}  # nothing needs a decision in this app


def test_dotnet_mini_is_classified_completely() -> None:
    found = matrix("dotnet-mini")
    assert found["pair"] == "aspnetcore->fastapi"
    assert found["summary"]["complete"] is True
    by = rows(found)
    assert by["GET /api/products/{id:int}"]["rule_id"] == "AN-EP-CONSTRAINT"
    assert by["GET /api/products"]["rule_id"] == "AN-EP-MINIMAL"
    assert by["POST /api/Orders"]["rule_id"] == "AN-EP-CONTROLLER"
    assert by["AppUser"]["rule_id"] == "AN-ENT-IDENTITY"
    assert by["AppUser.PasswordHash"]["rule_id"] == "AN-FLD-PASSWORD"
    assert by["Product.Price"]["rule_id"] == "AN-FLD-DECIMAL"
    assert by["AUTH-identity"]["rule_id"] == "AN-AUTH-IDENTITY-API"
    assert by["admin"]["rule_id"] == "AN-POL-POLICY"
    # The Identity framework tables match their prefix rule, not the catch-all.
    assert {by[t]["rule_id"] for t in ("AspNetRoles", "AspNetUserTokens")} == {"AN-FW-IDENTITY"}
    assert found["summary"]["manual"] == 0


def test_a_polymorphic_relation_needs_a_decision() -> None:
    model = {
        "entities": [
            {"id": "ENT-comment", "name": "Comment", "table": "comments", "fields": [],
             "relations": [{"name": "commentable", "kind": "polymorphic_many_to_one"}],
             "provenance": {"extractor": "static_laravel_model"}},
        ]
    }  # fmt: skip
    found = classify(model, "laravel")
    assert found is not None
    [row] = found["rows"]
    assert (row["rule_id"], row["mapping_status"]) == ("LV-ENT-POLYMORPHIC", "manual")


def test_gaps_are_manual_and_unknown_stacks_have_no_catalogue() -> None:
    found = classify({"known_gaps": [{"element_ref": "routes/web.php:40", "reason": "loop"}]},
                     "laravel")  # fmt: skip
    assert found is not None
    assert found["rows"][0]["mapping_status"] == "manual"
    assert classify({}, "django") is None


def test_a_catalogue_with_an_unknown_condition_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "broken-fastapi.yaml").write_text(
        "pair: x\nsource: broken\ntarget: y\nrules:\n"
        "  - {rule_id: X-1, kind: endpoint, when: {handlr_kind: view}, status: direct,"
        " target: t}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(compat, "CATALOGUES", tmp_path)
    catalogue.cache_clear()
    try:
        with pytest.raises(CatalogueError, match="unknown conditions"):
            catalogue("broken")
    finally:
        catalogue.cache_clear()

"""The prototype of a dossier (18 T5): the screens read from the code model, the operations a
change may carry, what a person's decisions leave of them, and the page they are drawn as."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.agents import transform, transform_prototype
from aifp.brand import styles
from aifp.transform import prototype
from tests.unit.test_transform import item, pack_of


@pytest.fixture(scope="module")
def blog() -> dict[str, Any]:
    return prototype.current(pack_of("laravel-mini"))


def change(key: str, operation: dict[str, Any], **values: Any) -> Any:
    return item(key, "prototype", kind="screen_change", title=f"Change {key}",
                data={"operation": operation, "source": "PR-001"}, **values)  # fmt: skip


def test_the_screens_as_they_are_come_from_endpoints_and_templates(blog: dict[str, Any]) -> None:
    screens = {s["id"]: s for s in blog["screens"]}
    assert list(screens) == ["post-list", "post-form", "post-detail", "comment-form",
                             "page-ui-auth-login"]  # fmt: skip
    assert blog["approximate"] is False
    listing = screens["post-list"]
    assert (listing["pattern"], listing["actions"]) == ("list", ["New post"])
    assert (listing["opens"], listing["creates"]) == ("post-detail", "post-form")
    assert [c["name"] for c in listing["columns"]][:2] == ["id", "user_id"]
    assert len(listing["rows"]) == 3
    # A form's fields are the endpoint's input rules.
    form = screens["post-form"]
    assert [(f["name"], f["required"]) for f in form["fields"]] == [
        ("title", True), ("body", True), ("published_at", False)]  # fmt: skip
    assert {f["name"]: f["type"] for f in form["fields"]} == {
        "title": "text", "body": "textarea", "published_at": "date"}  # fmt: skip
    assert screens["post-detail"]["actions"] == ["Edit", "Delete"]
    # Created under a parent (POST /api/posts/{post}/comments): still the comment's form.
    assert screens["comment-form"]["pattern"] == "form"
    # Sign-in has no data of its own: no list of "auths", only the page its template renders.
    login = screens["page-ui-auth-login"]
    assert (login["pattern"], login["actions"]) == ("form", ["Log in"])
    assert [n["screen"] for n in blog["navigation"]] == ["post-list", "comment-form",
                                                         "page-ui-auth-login"]  # fmt: skip


def test_no_secret_is_a_column_and_no_real_data_is_a_sample() -> None:
    clinic = prototype.current(pack_of("spring-mini"))
    for screen in clinic["screens"]:
        names = [c["name"] for c in screen.get("columns") or screen.get("fields") or []]
        assert not [n for n in names if "password" in n.lower() or "token" in n.lower()], screen
    assert prototype.sample("email", "email", 1) == "person1@example.test"
    assert prototype.sample("password_hash", "password", 0) == "••••••••"
    assert prototype.field_type("remember_token") == "password"
    assert prototype.field_type("x", ["string", "null"], ["odd"]) == "text"
    assert prototype.label_of("publishedAt") == "Published at"
    # A stack without a detailed model gets the declared routes, marked approximate.
    plain = prototype.current(pack_of("fastapi-mini"))
    assert plain["approximate"] is True
    assert [s["id"] for s in plain["screens"]] == ["health-list", "notes-list"]


def test_an_operation_is_checked_before_it_is_stored(blog: dict[str, Any]) -> None:
    known = [s["id"] for s in blog["screens"]]
    ok = prototype.clean_operation(
        {"op": "add_field", "screen": "post-form",
         "field": {"name": "Publish at", "type": "date", "required": True}}, known
    )  # fmt: skip
    assert ok == {"op": "add_field", "screen": "post-form",
                  "field": {"name": "publish_at", "label": "Publish at", "type": "date",
                            "required": True}}  # fmt: skip
    new = prototype.clean_operation(
        {"op": "add_screen", "screen": {"title": "Overview", "pattern": "dashboard",
                                         "stats": ["Posts", "Comments"],
                                         "columns": [{"name": "title"}]}}, known
    )  # fmt: skip
    assert new is not None
    assert (new["screen"]["id"], new["screen"]["pattern"]) == ("new-overview", "dashboard")
    for bad in (
        {"op": "explode", "screen": "post-form"},
        {"op": "add_field", "screen": "no-such-screen", "field": {"name": "x"}},
        {"op": "add_field", "screen": "post-form", "field": {}},
        {"op": "remove_field", "screen": "post-form", "name": ""},
        {"op": "add_action", "screen": "post-form", "label": "  "},
        {"op": "add_screen", "screen": {"title": "", "pattern": "list"}},
        {"op": "add_screen", "screen": {"title": "Board", "pattern": "kanban"}},
        {"op": "note", "screen": "post-form", "text": ""},
    ):
        assert prototype.clean_operation(bad, known) is None, bad


def test_the_proposed_prototype_follows_the_decisions(blog: dict[str, Any]) -> None:
    changes = [
        change("UI-001", {"op": "add_field", "screen": "post-form",
                          "field": {"name": "summary", "label": "Summary", "type": "text",
                                    "required": False}}, status="approved"),
        change("UI-002", {"op": "add_action", "screen": "post-detail", "label": "Send digest"}),
        change("UI-003", {"op": "remove_column", "screen": "post-list", "name": "user_id"},
               status="rejected"),
        change("UI-004", {"op": "note", "screen": "comment-form",
                          "text": "Held for approval before it shows."}, status="deferred"),
        change("UI-005", {"op": "add_screen",
                          "screen": {"id": "new-overview", "title": "Overview", "module": None,
                                     "pattern": "dashboard", "fields": [], "columns": [],
                                     "actions": [], "stats": ["Posts"], "text": ""}}),
        change("UI-006", {"op": "add_action", "screen": "new-overview", "label": "Export"}),
        change("UI-007", {"op": "remove_screen", "screen": "page-ui-auth-login"}),
        change("UI-008", {"op": "add_action", "screen": "page-ui-auth-login", "label": "x"}),
    ]  # fmt: skip
    assert [c.key for c in prototype.counted(changes)] == [
        "UI-001", "UI-002", "UI-005", "UI-006", "UI-007", "UI-008"]  # fmt: skip
    shown = prototype.proposed(blog, changes)
    screens = {s["id"]: s for s in shown["screens"]}
    form = screens["post-form"]
    assert form["variant"] == "changed"
    assert form["fields"][-1] == {"name": "summary", "label": "Summary", "type": "text",
                                  "required": False, "added": True}  # fmt: skip
    assert [c["item"] for c in form["changes"]] == ["UI-001"]
    assert screens["post-detail"]["actions"] == ["Edit", "Delete", "Send digest"]
    # Rejected and deferred changes leave their screens as they are.
    assert "user_id" in [c["name"] for c in screens["post-list"]["columns"]]
    assert "variant" not in screens["post-list"]
    assert "notes" not in screens["comment-form"]
    # A new screen, a later change on it, and a removed screen with a change that came after.
    overview = screens["new-overview"]
    assert (overview["variant"], overview["actions"]) == ("new", ["Export"])
    assert [c["item"] for c in overview["changes"]] == ["UI-005", "UI-006"]
    assert "page-ui-auth-login" not in screens
    assert shown["navigation"][-1] == {"label": "Overview", "screen": "new-overview"}
    assert prototype.summary(blog, shown) == {
        "screens_today": 5, "screens_proposed": 5, "new": 1, "changed": 2, "removed": 1,
        "approximate": False}  # fmt: skip
    # The base is never changed by drawing a proposal from it, down to a screen's own lists.
    assert [s["id"] for s in blog["screens"]][-1] == "page-ui-auth-login"
    assert all("changes" not in s for s in blog["screens"])
    untouched = {s["id"]: s for s in blog["screens"]}
    assert [f["name"] for f in untouched["post-form"]["fields"]] == ["title", "body",
                                                                     "published_at"]  # fmt: skip
    assert untouched["post-detail"]["actions"] == ["Edit", "Delete"]


def test_the_page_runs_nothing_and_escapes_what_it_is_given(blog: dict[str, Any]) -> None:
    hostile = change(
        "UI-001",
        {"op": "add_screen",
         "screen": {"id": "new-x", "title": '<script>alert("x")</script>', "module": None,
                    "pattern": "page", "fields": [], "columns": [], "actions": [],
                    "stats": [], "text": '"><img src=x onerror=alert(1)>'}},
    )  # fmt: skip
    shown = prototype.proposed(blog, [hostile])
    doc = prototype.page(shown, title="Blog & <Co>", style="glassmorphism", layout="topnav",
                         banner="Proposed")  # fmt: skip
    assert doc.startswith("<!doctype html>")
    assert "<script" not in doc.lower()
    assert "onerror=alert" not in doc.replace("&quot;", '"').split("<body>")[1] or (
        "&lt;img src=x onerror=alert(1)&gt;" in doc
    )
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in doc
    assert "<title>Blog &amp; &lt;Co&gt;</title>" in doc
    assert 'data-style="glassmorphism"' in doc
    assert doc.count('class="proto-screen"') == 6
    # Moving between screens is following a link: no script is needed.
    assert '<a class="nav-link" href="#post-list">Post</a>' in doc
    assert ".proto-screen:target { display: block; }" in doc
    assert '<a class="btn btn-primary" href="#post-form">New post</a>' in doc
    assert 'class="proto-topnav"' in doc
    dark = prototype.page(blog, title="Blog", mode="dark")
    assert '<html lang="en" data-theme="dark" data-style="minimalism">' in dark
    assert 'class="shell"' in dark  # the sidebar layout is the default
    # Every UI style of the catalog draws.
    for style in styles.STYLES:
        assert f'data-style="{style.key}"' in prototype.page(blog, title="Blog", style=style.key)


def test_a_change_is_described_in_a_sentence(blog: dict[str, Any]) -> None:
    titles = {s["id"]: s["title"] for s in blog["screens"]}
    assert (
        transform_prototype.describe(
            {"op": "add_field", "screen": "post-form", "field": {"label": "Summary"}}, titles
        )
        == "Adds the field **Summary** to **New post**."
    )
    assert (
        transform_prototype.describe({"op": "remove_screen", "screen": "comment-form"}, titles)
        == "Removes the screen **New comment**."
    )
    assert (
        transform_prototype.describe(
            {"op": "note", "screen": "post-form", "text": "The digest is sent for you."}, titles
        )
        == "On **New post**: The digest is sent for you."
    )
    listing = transform_prototype.screen_listing(blog)
    assert "- post-form [form] New post: title, body, published_at; actions: Save, Cancel" in (
        listing
    )
    overview = transform_prototype.overview_item(blog)
    assert overview.title == "The application's 5 screens as they are"
    assert overview.origin == "deterministic"
    assert "prototype" in transform.WRITERS
    assert transform.available("standard")[-1] == "prototype"
    assert "prototype" not in transform.available("quick")


def test_a_column_named_beside_the_operation_is_still_a_column() -> None:
    """A live model named the column with ``name``/``label`` instead of a ``field`` object."""
    known = ["loans-list"]
    beside = prototype.clean_operation(
        {"op": "add_column", "screen": "loans-list", "field": {}, "name": "",
         "label": "Recorded by"}, known)  # fmt: skip
    assert beside == {
        "op": "add_column",
        "screen": "loans-list",
        "field": {"name": "recorded_by", "label": "Recorded by", "type": "text", "required": False},
    }
    assert prototype.clean_operation({"op": "add_column", "screen": "loans-list"}, known) is None

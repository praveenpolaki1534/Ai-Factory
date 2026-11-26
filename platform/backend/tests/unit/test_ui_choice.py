"""The source's screens read from its templates, and the migration's UI choice: as it is, or in a
modern layout (15 §4 ``preservation``; P6 UI slice 1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.analysis import screen_pages
from aifp.analysis import laravel, views
from aifp.gates.runner import _read_shots
from aifp.migration import compat, plan, ui

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "laravel-mini"


@pytest.fixture(scope="module")
def model() -> dict[str, Any]:
    return laravel.extract(FIXTURE)


def test_laravel_mini_has_its_login_screen_and_layout(model: dict[str, Any]) -> None:
    assert model["schema_version"] == "1.5.0"
    [screen] = model["screens"]
    assert (screen["id"], screen["name"], screen["endpoint_id"]) == (
        "UI-auth-login", "Log in", "EP-auth-show-login",
    )  # fmt: skip
    assert screen["template"] == "resources/views/auth/login.blade.php"
    assert [(f["name"], f["type"], f["label"], f["required"]) for f in screen["fields"]] == [
        ("email", "email", "Email address", True),
        ("password", "password", "Password", True),
        ("remember", "checkbox", "Remember me", False),  # labelled by its wrapping label
    ]
    assert screen["actions"] == [{"label": "Log in", "method": "POST", "target": "/login"}]
    [layout] = model["layouts"]
    assert (layout["id"], screen["layout_id"]) == ("LAYOUT-layouts-app", "LAYOUT-layouts-app")
    assert [n["label"] for n in layout["navigation"]] == ["Home", "Posts", "Log in"]
    assert layout["signed_in_parts"] is True  # @auth: the log-out form
    assert model["coverage"]["screens"] == 1
    # A screen is an element of the migration like any other (15 §11).
    rows = compat.classify(model, "laravel")["rows"]  # type: ignore[index]
    assert [r["rule_id"] for r in rows if r["kind"] == "screen"] == ["LV-SCREEN"]


def test_a_template_is_read_without_running_it() -> None:
    read = views.read(
        """@extends('layouts.admin')
@section('title', 'Edit "post"')
<h1>Edit {{ $post->title }}</h1>
<form method="post" action="{{ route('posts.update', $post) }}">
  @csrf <input type="hidden" name="_method" value="PUT">
  <label for="t">Title</label><input id="t" name="title" maxlength="200" required>
  <select name="status"><option>draft</option></select>
  <textarea name="body"></textarea>
  <button>Save</button> <button type="button">Preview</button>
</form>
<a href="{{ url('/posts') }}">Back</a> <a href="/help">Help &amp; FAQ</a>"""
    )
    assert read["extends"] == "layouts.admin"
    assert read["heading"] == "Edit"  # what the template says; the echo is the record's
    # Hidden fields are the framework's; select and textarea are fields too.
    assert [(f["name"], f["type"], f["label"]) for f in read["fields"]] == [
        ("title", "text", "Title"), ("status", "select", None), ("body", "textarea", None),
    ]  # fmt: skip
    # Only submit buttons are actions, with their form's method and named route.
    assert read["actions"] == [{"label": "Save", "method": "POST", "target": "route:posts.update"}]
    assert read["links"] == [{"label": "Help & FAQ", "target": "/help"}]  # echo-only href dropped
    assert views.blade_template(FIXTURE, "../../etc/passwd") is None
    assert views.blade_template(FIXTURE, "auth.missing") is None


def test_the_choice_defaults_to_the_same_ui_and_knows_its_layouts() -> None:
    assert ui.choice(None) == {"mode": "same"}
    assert ui.choice({"mode": "same", "layout": "sidebar"}) == {"mode": "same"}
    assert ui.choice({"mode": "modernize", "layout": "dashboard"}) == {
        "mode": "modernize", "layout": "dashboard",
    }  # fmt: skip
    with pytest.raises(ValueError, match="unknown layout"):
        ui.choice({"mode": "modernize", "layout": "glass"})
    assert [x["id"] for x in ui.catalog()] == ["sidebar", "topnav", "dashboard", "split"]


def _tasks(model: dict[str, Any], choice: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    matrix = compat.classify(model, "laravel")
    assert matrix is not None
    keys = {s.element_id: f"REQ-{n}" for n, s in enumerate(plan.requirements(model, matrix))}
    built = plan.build(model, matrix, keys, source_stack="laravel", ui=choice)
    return {t["key"]: t for t in built["tasks"]}


def test_the_same_ui_rebuilds_the_sources_pages(model: dict[str, Any]) -> None:
    tasks = _tasks(model, None)
    shell = tasks["ui-shell"]["spec"]
    assert "source/resources/views/layouts/app.blade.php" in shell
    assert "Home, Posts, Log in" in shell  # the source's navigation
    auth = tasks["screens-auth"]
    assert "Log in: source/resources/views/auth/login.blade.php" in auth["spec"]
    assert "Email address, Password, Remember me" in auth["spec"]
    # The screen's UI- requirement is claimed by its module's screen task.
    keys = {s.element_id: f"REQ-{n}" for n, s in enumerate(plan.requirements(
        model, compat.classify(model, "laravel")))}  # type: ignore[arg-type]  # fmt: skip
    assert keys["UI-auth-login"] in auth["requirements"]


def test_a_modern_layout_redesigns_the_shell_and_every_screen(model: dict[str, Any]) -> None:
    tasks = _tasks(model, {"mode": "modernize", "layout": "split"})
    shell = tasks["ui-shell"]["spec"]
    assert "List and detail layout the person chose" in shell
    assert "source/resources/views" not in shell  # the source's look is not the reference
    assert "Navigation entries: Auth, Post, Comment." in shell
    posts = tasks["screens-post"]["spec"]
    assert "Lay the pages out in the List and detail layout" in posts
    # A redesigned page keeps its fields and actions.
    assert (
        "keep their fields and actions: Log in (source/resources/views/auth/login.blade.php)."
        in tasks["screens-auth"]["spec"]
    )


def test_the_pages_a_browser_can_open_as_they_are(model: dict[str, Any]) -> None:
    """P6 UI slice 2: the screens whose endpoint is a GET without path parameters."""
    assert screen_pages(model) == [{"key": "UI-auth-login", "path": "/login"}]
    with_record = {
        "endpoints": [{"id": "EP-show", "method": "GET", "path": "/posts/{post}"}],
        "screens": [{"id": "UI-posts-show", "endpoint_id": "EP-show"}],
    }
    assert screen_pages(with_record) == []  # it shows one record, which an empty database lacks


def test_only_the_browsers_own_pictures_are_read_back(tmp_path: Path) -> None:
    png = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + b"data"
    (tmp_path / "0000.png").write_bytes(png)
    (tmp_path / "0001.png").write_bytes(b"<html>not a picture</html>")
    (tmp_path / "secret.txt").write_text("x", encoding="utf-8")
    (tmp_path / "results.json").write_text(
        json.dumps([
            {"key": "UI-a", "path": "/a", "status": 200, "title": "A", "file": "0000.png",
             "console_errors": ["boom"]},
            {"key": "UI-b", "path": "/b", "status": 200, "title": "B", "file": "0001.png"},
            {"key": "UI-c", "path": "/c", "file": "../secret.txt", "error": "x"},
            "junk",
        ]),
        encoding="utf-8",
    )  # fmt: skip
    shots = _read_shots(tmp_path)
    assert shots is not None
    assert [(s["key"], s["png"] is not None) for s in shots] == [
        ("UI-a", True), ("UI-b", False), ("UI-c", False),
    ]  # fmt: skip
    assert shots[0]["png"] == png
    assert shots[0]["console_errors"] == ["boom"]
    assert _read_shots(tmp_path / "missing") is None


# laravel-mini's login page as the browser measured it (P6 UI slice 3), trimmed.
OUTLINE: list[dict[str, Any]] = [
    {"tag": "body", "text": "", "rect": None,
     "style": {"color": "rgb(34, 34, 34)", "background": "rgb(250, 248, 243)",
               "font": "Georgia, serif", "size": "16px", "weight": "400", "radius": "0px"}},
    {"tag": "header", "text": "Mini Blog", "rect": [0, 0, 1280, 42],
     "style": {"color": "rgb(255, 255, 255)", "background": "rgb(44, 62, 80)",
               "font": "Georgia, serif", "size": "16px", "weight": "400", "radius": "0px"}},
    {"tag": "main", "text": "Log in", "rect": [264, 74, 752, 141],
     "style": {"color": "rgb(34, 34, 34)", "background": "rgba(0, 0, 0, 0)",
               "font": "Georgia, serif", "size": "16px", "weight": "400", "radius": "0px"}},
    {"tag": "h1", "text": "Log in", "rect": [280, 74, 720, 37],
     "style": {"color": "rgb(34, 34, 34)", "background": "rgba(0, 0, 0, 0)",
               "font": "Georgia, serif", "size": "32px", "weight": "700", "radius": "0px"}},
]  # fmt: skip


def test_a_measured_page_becomes_the_facts_a_rebuild_matches() -> None:
    assert ui.measured(OUTLINE) == (
        "page background #faf8f3, text #222222, font Georgia 16px; a header 42 px tall across "
        "the top, background #2c3e50, text #ffffff; content in a column 752 px wide starting at "
        "x 264; the main heading 32px 700"
    )
    assert ui.measured([]) == ""


def test_the_briefs_point_at_the_pictures(model: dict[str, Any]) -> None:
    shots = {
        "UI-auth-login": {
            "png": "docs/migration/screens/UI-auth-login.png",
            "json": "docs/migration/screens/UI-auth-login.json",
            "measured": ui.measured(OUTLINE),
        }
    }
    matrix = compat.classify(model, "laravel")
    assert matrix is not None
    keys = {s.element_id: f"REQ-{n}" for n, s in enumerate(plan.requirements(model, matrix))}

    def specs(choice: dict[str, Any] | None) -> dict[str, str]:
        built = plan.build(model, matrix, keys, source_stack="laravel", ui=choice, shots=shots)
        return {t["key"]: t["spec"] for t in built["tasks"]}

    same = specs(None)
    # The same UI: the shell matches the measured look; the page its picture and outline.
    assert "header 42 px tall across the top, background #2c3e50" in same["ui-shell"]
    assert "docs/migration/screens/UI-auth-login.json; match them" in same["ui-shell"]
    assert (
        "as a browser showed it: docs/migration/screens/UI-auth-login.png" in same["screens-auth"]
    )
    modern = specs({"mode": "modernize", "layout": "sidebar"})
    # A redesign takes what the page holds from the picture, not its look.
    assert "#2c3e50" not in modern["ui-shell"]
    assert (
        "What they hold today (not their look): docs/migration/screens/UI-auth-login.png"
        in modern["screens-auth"]
    )

"""What a write does to the data (P6 slice 12, 15 §5.8 step 3): the effects between two readings
of the application's tables, the same function for the source and the target."""

from __future__ import annotations

from typing import Any

from aifp.gates.equivalence import with_effects
from aifp.migration import effects, golden

BEFORE: dict[str, dict[str, Any]] = {
    "posts": {"key": ["id"], "rows": [
        {"id": 1, "user_id": 1, "title": "Hello", "created_at": "2026-11-19T10:00:00",
         "updated_at": "2026-11-19T10:00:00", "deleted_at": None},
    ]},
    "comments": {"key": ["id"], "rows": []},
}  # fmt: skip


def after(**changes: Any) -> dict[str, dict[str, Any]]:
    posts = [dict(r) for r in BEFORE["posts"]["rows"]]
    comments: list[dict[str, Any]] = []
    if "title" in changes:
        posts[0].update(title=changes["title"], updated_at="2026-11-19T11:00:00")
    if changes.get("new_post"):
        posts.append({"id": 2, "user_id": 1, "title": "Golden case",
                      "created_at": "2026-11-19T11:00:00", "updated_at": "2026-11-19T11:00:00",
                      "deleted_at": None})  # fmt: skip
    if changes.get("comment"):
        comments.append({"id": 5, "post_id": 1, "body": "Golden case"})
    if changes.get("deleted"):
        posts = posts[1:]
    return {"posts": {"key": ["id"], "rows": posts}, "comments": {"key": ["id"], "rows": comments}}


def test_the_effects_of_a_write() -> None:
    assert effects.diff(BEFORE, BEFORE) == {}  # a read changes nothing
    assert effects.diff(BEFORE, after(new_post=True, comment=True)) == {
        "comments": {"added": [{"body": "Golden case", "id": "<any:integer>",
                                "post_id": "<any:integer>"}], "removed": 0, "changed": []},
        "posts": {"added": [{"deleted_at": None, "id": "<any:integer>", "title": "Golden case",
                             "user_id": "<any:integer>"}], "removed": 0, "changed": []},
    }  # fmt: skip
    # An update: the changed columns, keyed by the record; updated_at says nothing.
    assert effects.diff(BEFORE, after(title="Golden case")) == {
        "posts": {"added": [], "removed": 0,
                  "changed": [{"key": [1], "columns": {"title": "Golden case"}}]},
    }  # fmt: skip
    assert effects.diff(BEFORE, after(deleted=True)) == {
        "posts": {"added": [], "removed": 1, "changed": []}
    }
    # A soft delete is a change.
    soft = after()
    soft["posts"]["rows"][0]["deleted_at"] = "2026-11-19T12:00:00"
    assert effects.diff(BEFORE, soft)["posts"]["changed"] == [
        {"key": [1], "columns": {"deleted_at": "<any:string>"}}
    ]


def test_a_reading_keeps_the_entities_tables() -> None:
    tables = [
        {"table": "posts", "columns": ["id"], "key": ["id"], "total": 1, "rows": [{"id": 1}]},
        {"table": "sessions", "columns": ["id"], "key": ["id"], "total": 1, "rows": [{"id": "x"}]},
    ]
    assert effects.reading(tables, ["posts", "users"]) == {
        "posts": {"key": ["id"], "rows": [{"id": 1}]}
    }


def test_the_target_is_held_to_the_same_effects() -> None:
    """The replay's readings become each write's effects, compared with the recorded ones."""
    case = {
        "case_id": "GC-post-store-valid-signed_in", "kind": "signed_in", "class": "standard",
        "request": {"method": "POST", "path": "/api/posts"},
        "expected": {"status": 201, "db_effects": effects.diff(BEFORE, after(new_post=True))},
    }  # fmt: skip
    stored = after(new_post=True)
    saved = {"rows_before": BEFORE, "results": [
        {"case_id": case["case_id"], "status": 201, "rows_after": stored}]}  # fmt: skip
    with_effects(saved)
    assert "rows_before" not in saved
    [verdict] = golden.evaluate([case], saved)
    assert (verdict.equal, verdict.differences) == (True, [])
    # A target that answers 201 without saving the post.
    unsaved = {"rows_before": BEFORE, "results": [
        {"case_id": case["case_id"], "status": 201, "rows_after": BEFORE}]}  # fmt: skip
    with_effects(unsaved)
    [verdict] = golden.evaluate([case], unsaved)
    assert verdict.equal is False
    assert verdict.differences[0].startswith("data changed: {}; expected: {")
    # Tables that could not be read are said so, not passed.
    unread = {"rows_before": {"__error__": "OperationalError"}, "results": [
        {"case_id": case["case_id"], "status": 201, "rows_after": stored}]}  # fmt: skip
    with_effects(unread)
    [verdict] = golden.evaluate([case], unread)
    assert verdict.differences == ["the target's tables could not be read for the write's effects"]

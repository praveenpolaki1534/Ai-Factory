"""What an anonymised audit entry keeps (05 §11 step 4): numbers, booleans, nulls and
identifiers, in the same structure; every other string goes."""

from __future__ import annotations

from aifp.iam.audit import anonymised

ID = "01a1f9b7-f024-72d7-83ee-8ae83d2ed62c"


def test_names_go_and_counts_and_ids_stay() -> None:
    details = {
        "name": "Acme Shop",
        "email": "someone@example.com",
        "slug": "acme-shop",
        "projects": 2,
        "cost": 1.5,
        "done": True,
        "reason": None,
        "user_id": ID,
        "rows": {"run_events": 10, "label": "Release"},
        "fields": ["name", "settings"],
        "members": [{"id": ID, "display_name": "Sam"}, "Sam"],
    }
    assert anonymised(details) == {
        "projects": 2,
        "cost": 1.5,
        "done": True,
        "reason": None,
        "user_id": ID,
        "rows": {"run_events": 10},
        "fields": [],
        "members": [{"id": ID}],
    }


def test_nothing_else_is_kept() -> None:
    assert anonymised({}) == {}
    assert anonymised({"at": "2026-11-20T10:00:00+00:00"}) == {}

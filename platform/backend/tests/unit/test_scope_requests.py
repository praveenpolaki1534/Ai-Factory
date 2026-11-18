"""A person's feature request (aifp.agents.scope_requests): the analyst's answer is cleaned and
checked before anything changes; the scope is shown to it with the closest features in full."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from aifp.agents import scope_requests as requests
from aifp.requirements import scope as store


def item(title: str, *, module: str = "courses", release: int = 1, **kw: object) -> store.Item:
    fields: dict[str, object] = {
        "id": uuid4(),
        "position": 1,
        "module_key": module,
        "title": title,
        "story": "",
        "description": f"About {title.lower()}.",
        "roles": [],
        "acceptance": [],
        "tier": "prd",
        "priority": "must",
        "size": "M",
        "rationale": "",
        "source_refs": [],
        "selected": True,
        "release_no": release,
        "requirement_id": None,
        **kw,
    }
    return store.Item(**fields)  # type: ignore[arg-type]


def scope(*items: store.Item, status: str = "proposed") -> store.Scope:
    return store.Scope(
        id=uuid4(),
        version=1,
        status=status,
        domain="Learning management",
        summary="An LMS.",
        roles=[{"name": "Instructor"}],
        modules=[{"key": "courses", "name": "Courses", "purpose": "catalogue", "release": 1}],
        error=None,
        cost_usd=None,
        approved_at=None,
        created_at=datetime.now(UTC),
        items=list(items),
    )


def answer(**fields: object) -> str:
    base: dict[str, object] = {
        "decision": "new",
        "feature": 0,
        "reason": "  Fits   nowhere else. ",
        "title": "Course certificates",
        "story": "As a student, I want a certificate",
        "description": "A PDF certificate when a course is completed.",
        "roles": ["Student"],
        "acceptance": ["A PDF is issued", ""],
        "module": "Course Certificates!",
        "module_name": "",
        "priority": "urgent",
        "size": "XL",
    }
    return json.dumps({**base, **fields})


def test_a_new_feature_is_cleaned() -> None:
    decision = requests.clean(answer(), {})
    assert decision["decision"] == "new"
    assert decision["target"] is None
    assert decision["reason"] == "Fits nowhere else."
    assert decision["acceptance"] == ["A PDF is issued"]
    assert decision["module"] == "course_certificates"
    assert decision["module_name"] == "Course Certificates"
    # Values outside the schema fall back to the defaults.
    assert (decision["priority"], decision["size"]) == ("should", "M")


def test_exists_and_extend_must_name_a_listed_feature() -> None:
    known = uuid4()
    assert requests.clean(answer(decision="exists", feature=3), {3: known})["target"] == known
    with pytest.raises(ValueError, match="names no listed feature"):
        requests.clean(answer(decision="extend", feature=4), {3: known})
    with pytest.raises(ValueError, match="needs what to add"):
        requests.clean(
            answer(decision="extend", feature=3, description="", acceptance=[]), {3: known}
        )
    with pytest.raises(ValueError, match="no decision"):
        requests.clean(answer(decision="maybe"), {})
    with pytest.raises(ValueError, match="needs a title"):
        requests.clean(answer(title=" "), {})


def test_the_closest_features_are_shown_in_full() -> None:
    near = item("Course enrolment", acceptance=["A student enrols"])
    far = item("Audit log", module="admin", release=3, selected=False)
    text, numbers = requests.listing(
        scope(near, far), 0, "Waitlist when a course enrolment is full"
    )
    assert numbers == {1: near.id, 2: far.id}
    assert (
        "[1] courses | release 1 | chosen | Course enrolment\n    About course enrolment." in text
    )
    assert "Acceptance: A student enrols" in text
    assert "[2] admin | release 3 | left out | Audit log\n" in text + "\n"
    assert "About audit log" not in text  # not close to the request: its title only


def test_a_requested_feature_never_lands_in_a_built_release() -> None:
    proposed = scope()
    approved = scope(status="approved")
    assert store.request_release(proposed, 0, None, 2) == 2  # the module's own release
    assert store.request_release(proposed, 0, 1, 2) == 1  # the person's choice
    assert store.request_release(approved, 1, None, 1) == 2  # the next release to build
    assert store.request_release(approved, 1, 1, 1) == 2  # release 1 is built: not offered
    assert store.request_release(approved, 1, 3, 1) == 3
    assert store.request_release(approved, store.MAX_RELEASE, None, 1) == store.MAX_RELEASE

"""A project's configuration (FR-DEL-06, E9.3, P9 slice 4): exported as one JSON file with its
settings, specification and brand, and nothing derived or installation-bound; imported as a new
project that exports the same file; a file with any part refused creates nothing, and a logo is
checked as an upload is. Real PostgreSQL through the API."""

from __future__ import annotations

import base64
import hashlib
from typing import Any
from uuid import UUID

from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


async def seeded(user: ApiUser) -> UUID:
    made = await user.post(
        "/api/v1/projects",
        json={
            "name": "Notes",
            "mode": "build",
            "app_type": "web_app",
            "description": "Notes with tags.",
            "tech_stack": {"backend": "fastapi", "frontend": "react"},
            "ai_mode": "quality",
            "settings": {"require_plan_approval": True, "max_tokens_per_task": 500_000},
        },
    )
    assert made.status_code == 201, made.text
    project = UUID(made.json()["id"])
    return project


async def test_a_configuration_round_trips_into_a_new_project(
    users: Users, db_urls: tuple[str, str]
) -> None:
    owner_url = db_urls[1]
    user = await users.register("config@export.test", "Config Co")
    project = await seeded(user)
    # The readiness loop's settings and a key the configuration does not carry.
    await owner_sql(
        owner_url,
        "UPDATE projects SET settings = settings || CAST(:extra AS jsonb) WHERE id = :p",
        {"p": project, "extra": '{"readiness": {"target": 9, "max_rounds": 2}, "internal": 1}'},
    )
    for key, kind, parent, title in (
        ("REQ-001", "functional", None, "Notes are saved"),
        ("US-001", "user_story", None, "As a writer I tag notes"),
        ("AC-001.1", "acceptance_criterion", "US-001", "A tag can be removed"),
    ):
        await owner_sql(
            owner_url,
            "INSERT INTO project_requirements (id, organization_id, project_id, req_key, kind, "
            "parent_id, title, description, priority, req_status, impl_status, release_no, "
            "created_by) VALUES (gen_random_uuid(), :o, :p, :k, :kind, (SELECT id FROM "
            "project_requirements WHERE project_id = :p AND req_key = :parent), :t, 'Details.', "
            "'must', 'confirmed', 'implemented', 1, 'agent')",
            {"o": user.org_id, "p": project, "k": key, "kind": kind, "parent": parent, "t": title},
        )
    await owner_sql(
        owner_url,
        "INSERT INTO project_brands (organization_id, project_id, app_name, tagline, theme_key, "
        "custom, logo_kind, logo_media_type, logo, logo_sha256) VALUES (:o, :p, 'Notely', "
        "'Notes that stay', 'ocean', CAST(:custom AS jsonb), 'upload', 'image/png', :logo, :sha)",
        {"o": user.org_id, "p": project, "custom": '{"highlights": ["Tags"]}', "logo": PNG,
         "sha": hashlib.sha256(PNG).hexdigest()},
    )  # fmt: skip

    # Export: a JSON attachment for editors, not for viewers.
    exported = await user.get(f"/api/v1/projects/{project}/configuration")
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-disposition"] == (
        'attachment; filename="notes-configuration.json"'
    )
    document: dict[str, Any] = exported.json()
    assert (document["schema"], document["version"]) == ("aifp.project-configuration", 1)
    assert document["project"] == {
        "name": "Notes", "description": "Notes with tags.", "mode": "build", "app_type": "web_app",
        "tech_stack": {"backend": "fastapi", "frontend": "react"}, "source_stack": None,
        "target_stack": None, "ai_mode": "quality", "autonomy": "supervised",
        "settings": {"require_plan_approval": True, "max_tokens_per_task": 500_000,
                     "readiness": {"auto": True, "target": 9.0, "max_rounds": 2}},
    }  # fmt: skip
    assert [(r["key"], r["parent"]) for r in document["requirements"]] == [
        ("AC-001.1", "US-001"), ("REQ-001", None), ("US-001", None)
    ]  # fmt: skip
    assert "impl_status" not in document["requirements"][0]
    brand = document["brand"]
    assert (brand["app_name"], brand["theme_key"], brand["highlights"]) == (
        "Notely", "ocean", ["Tags"]
    )  # fmt: skip
    assert base64.b64decode(brand["logo"]["data"]) == PNG
    viewer = await users.register("viewer@export.test")
    await add_org_member(owner_url, user.org_id, viewer.id, "member")
    granted = await user.put(
        f"/api/v1/projects/{project}/members/{viewer.id}", json={"role": "viewer"}
    )
    assert granted.status_code in {200, 201}, granted.text
    assert (await viewer.get(f"/api/v1/projects/{project}/configuration")).status_code == 403

    # Import: a new project with the same configuration, which exports the same file.
    imported = await user.post(
        "/api/v1/projects/import", json={"name": "Notes copy", "configuration": document}
    )
    assert imported.status_code == 201, imported.text
    copy = UUID(imported.json()["id"])
    assert copy != project
    again = (await user.get(f"/api/v1/projects/{copy}/configuration")).json()
    for doc in (document, again):
        doc.pop("exported_at")
        doc["project"].pop("name")
    assert again == document
    rows = await owner_sql(
        owner_url,
        "SELECT impl_status, created_by FROM project_requirements WHERE project_id = :p",
        {"p": copy},
    )
    assert {(r.impl_status, r.created_by) for r in rows} == {("not_implemented", "user")}
    [kept] = await owner_sql(
        owner_url, "SELECT logo_sha256 FROM project_brands WHERE project_id = :p", {"p": copy}
    )
    assert kept.logo_sha256 == hashlib.sha256(PNG).hexdigest()

    # A file with any part refused creates nothing.
    def broken(**changes: Any) -> dict[str, Any]:
        bad = {**document, "project": {**document["project"], "name": "Broken"}}
        bad.update(changes)
        return {"configuration": bad}

    orphan = [{**document["requirements"][0], "parent": "US-009"}]
    for body, status in (
        (broken(requirements=orphan), 422),
        (broken(brand={**brand, "theme_key": "no-such-theme"}), 422),
        (broken(brand={**brand, "logo": {"media_type": "image/svg+xml", "data": base64.b64encode(
            b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"
        ).decode()}}), 422),
        (broken(project={**document["project"], "name": "Broken",
                         "settings": {"internal": 1}}), 422),
        (broken(version=2), 422),
    ):  # fmt: skip
        refused = await user.post("/api/v1/projects/import", json=body)
        assert refused.status_code == status, refused.text
    left = await owner_sql(owner_url, "SELECT count(*) FROM projects WHERE name = 'Broken'", {})
    assert left[0][0] == 0

    audit = await owner_sql(
        owner_url,
        "SELECT action FROM audit_logs WHERE action LIKE 'project.configuration_%' ORDER BY id",
        {},
    )
    assert [r.action for r in audit] == [
        "project.configuration_export", "project.configuration_import",
        "project.configuration_export",
    ]  # fmt: skip

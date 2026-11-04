"""Projects API against the real database (13 §2.5, 05 §5.6 cursors, 13 §1.8 ETags)."""

from __future__ import annotations

from tests.integration.conftest import Users, owner_sql


async def test_project_lifecycle(users: Users, db_urls: tuple[str, str]) -> None:
    alice = await users.register("alice@projects.test", "Shopco")
    created = await alice.post(
        "/api/v1/projects",
        json={
            "name": "Shopfront",
            "mode": "build",
            "app_type": "fullstack",
            "description": "E-commerce with cart and payments",
            "tech_stack": {"recommend": True},
            "settings": {"require_plan_approval": True},
        },
    )
    assert created.status_code == 201, created.text
    project = created.json()
    pid = project["id"]
    assert created.headers["location"] == f"/api/v1/projects/{pid}"
    assert project["slug"] == "shopfront"
    assert project["status"] == "created"
    assert project["my_role"] == "maintainer"
    assert project["stats"] == {"documents": 0}
    assert project["active_run"] is None
    assert project["current_version"] is None
    assert project["created_at"].endswith("Z")

    # Same name again gets a unique slug within the org.
    again = await alice.post("/api/v1/projects", json={"name": "Shopfront", "mode": "build"})
    assert again.json()["slug"] == "shopfront-2"

    got = await alice.get(f"/api/v1/projects/{pid}")
    etag = got.headers["etag"]
    stale = await alice.patch(
        f"/api/v1/projects/{pid}", json={"ai_mode": "quality"}, headers={"If-Match": '"stale"'}
    )
    assert stale.status_code == 412
    updated = await alice.patch(
        f"/api/v1/projects/{pid}",
        json={"ai_mode": "quality", "visibility": "organization"},
        headers={"If-Match": etag},
    )
    assert updated.status_code == 200
    assert updated.json()["ai_mode"] == "quality"
    assert updated.headers["etag"] != etag

    unknown = await alice.patch(f"/api/v1/projects/{pid}", json={"budget_usd": "5"})
    assert unknown.status_code == 422  # unknown fields are rejected, not silently ignored

    deleted = await alice.delete(f"/api/v1/projects/{pid}")
    assert deleted.status_code == 202
    assert deleted.json()["restorable_until"] > deleted.json()["deleted_at"]
    assert (await alice.get(f"/api/v1/projects/{pid}")).status_code == 404
    restored = await alice.post(f"/api/v1/projects/{pid}/restore")
    assert restored.status_code == 200
    assert (await alice.get(f"/api/v1/projects/{pid}")).status_code == 200

    actions = [
        r[0]
        for r in await owner_sql(
            db_urls[1],
            "SELECT action FROM audit_logs WHERE project_id = :p ORDER BY id",
            {"p": pid},
        )
    ]
    assert actions == ["project.create", "project.update", "project.delete", "project.restore"]


async def test_listing_filters_sorting_and_cursor_pagination(users: Users) -> None:
    bob = await users.register("bob@projects.test")
    names = ["Delta", "alpha", "Charlie", "bravo", "Echo"]
    for index, name in enumerate(names):
        mode = "modernize" if index % 2 else "build"
        assert (
            await bob.post("/api/v1/projects", json={"name": name, "mode": mode})
        ).status_code == 201

    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, str | int] = {"sort": "name", "limit": 2}
        if cursor:
            params["cursor"] = cursor
        page = (await bob.get("/api/v1/projects", params=params)).json()
        seen += [p["name"] for p in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == sorted(names)  # byte order; collation-aware sorting is a later refinement
    assert len(seen) == len(set(seen)) == 5

    newest_first = (await bob.get("/api/v1/projects", params={"sort": "-created_at"})).json()
    assert [p["name"] for p in newest_first["items"]] == list(reversed(names))

    modernize = (await bob.get("/api/v1/projects", params={"mode": "modernize"})).json()
    assert sorted(p["name"] for p in modernize["items"]) == ["alpha", "bravo"]  # odd indices
    search = (await bob.get("/api/v1/projects", params={"q": "RAV"})).json()
    assert [p["name"] for p in search["items"]] == ["bravo"]
    wildcard = (await bob.get("/api/v1/projects", params={"q": "%"})).json()
    assert wildcard["items"] == []  # LIKE metacharacters are escaped

    bad = await bob.get("/api/v1/projects", params={"cursor": "garbage"})
    assert bad.status_code == 422

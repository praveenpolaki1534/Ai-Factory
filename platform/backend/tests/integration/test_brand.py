"""Look and feel: the application's name, tagline, theme and logo, against real PostgreSQL. The
logo designer's answer is stored directly (its parser is covered by the unit tests)."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.brand import designer, service
from aifp.core.db import tenant_transaction
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
CLEAN_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><metadata>tool</metadata>'
    '<circle cx="32" cy="32" r="30" fill="#047857"/></svg>'
)


async def test_a_brand_starts_from_defaults_and_takes_a_name_theme_and_logo(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project = await org_with_project(users, "brand@look.test")
    base = f"/api/v1/projects/{project}/brand"

    # Nothing chosen yet: the project's name, a suggested theme and a monogram.
    fresh = (await user.get(base)).json()
    assert (fresh["app_name"], fresh["app_name_set"], fresh["tagline"]) == ("Shop", False, None)
    assert fresh["theme_chosen"] is False
    assert fresh["theme_key"] == fresh["suggested"][0]
    assert len(fresh["themes"]) >= 12
    assert fresh["logo"]["kind"] == "monogram"
    assert fresh["ideas"] == {"status": "none", "items": [], "error": None, "cost_usd": None}
    monogram = await user.get(fresh["logo"]["url"])
    assert monogram.status_code == 200
    assert monogram.headers["content-type"] == "image/svg+xml"
    assert "sandbox" in monogram.headers["content-security-policy"]
    assert ">S</text>" in monogram.text

    # A suggestion follows the product: an approved LMS scope suggests the academic theme.
    await owner_sql(
        db_urls[1],
        "INSERT INTO project_scopes (id, organization_id, project_id, version, status, domain, "
        "summary) VALUES (gen_random_uuid(), :o, :p, 1, 'approved', 'Learning management "
        "system for schools', 'Teachers run courses and exams. Students learn.')",
        {"o": user.org_id, "p": project},
    )
    suggested = (await user.get(base)).json()
    assert suggested["suggested"][0] == "scholar"
    assert suggested["domain"] == "Learning management system for schools"
    assert suggested["tagline"] == "Teachers run courses and exams."

    named = await user.patch(
        base,
        json={
            "app_name": "  Academy   LMS ",
            "tagline": "Learning, run well.",
            "theme_key": "slate",
        },
    )
    assert named.status_code == 200, named.text
    body = named.json()
    assert (body["app_name"], body["tagline"], body["theme_key"]) == (
        "Academy LMS",
        "Learning, run well.",
        "slate",
    )
    assert (body["app_name_set"], body["theme_chosen"]) == (True, True)
    unknown = await user.patch(base, json={"theme_key": "neon-dreams"})
    assert unknown.status_code == 422
    assert "no theme 'neon-dreams'" in unknown.text
    # A field left out stays; null goes back to the default.
    reset = (await user.patch(base, json={"app_name": None})).json()
    assert (reset["app_name"], reset["theme_key"]) == ("Shop", "slate")

    # Uploads: an SVG that runs code is refused with the reason; a clean one is rebuilt.
    unsafe = await user.put(
        f"{base}/logo",
        files={"file": ("logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>')},
    )
    assert unsafe.status_code == 422
    assert "onload attribute runs code" in unsafe.text
    uploaded = await user.put(
        f"{base}/logo", files={"file": ("logo.svg", CLEAN_SVG.encode(), "image/svg+xml")}
    )
    assert uploaded.status_code == 200, uploaded.text
    logo = uploaded.json()["logo"]
    assert (logo["kind"], logo["media_type"]) == ("upload", "image/svg+xml")
    served = await user.get(logo["url"])
    assert "<circle" in served.text
    assert "metadata" not in served.text
    png = (await user.put(f"{base}/logo", files={"file": ("logo.png", PNG, "image/png")})).json()
    assert png["logo"]["media_type"] == "image/png"
    assert (await user.get(png["logo"]["url"])).content == PNG
    back = await user.delete(f"{base}/logo")
    assert back.json()["logo"]["kind"] == "monogram"

    # Logo ideas: a worker job proposes them; one becomes the logo.
    asked = await user.post(f"{base}/logo/ideas")
    assert asked.status_code == 202, asked.text
    assert asked.json()["ideas"]["status"] == "generating"
    again = await user.post(f"{base}/logo/ideas")
    assert again.json()["ideas"]["status"] == "generating"  # not asked twice
    jobs = await owner_sql(
        db_urls[1],
        "SELECT payload ->> 'project_id' FROM jobs WHERE job_type = :t",
        {"t": designer.JOB},
    )
    assert [r[0] for r in jobs] == [str(project)]
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await service.store_ideas(
            s,
            organization_id=user.org_id,
            project_id=project,
            ideas=designer.parse(
                '{"logos": [{"name": "Open book", "concept": "A book.", "svg": '
                '"<svg xmlns=\\"http://www.w3.org/2000/svg\\" viewBox=\\"0 0 64 64\\">'
                '<rect width=\\"64\\" height=\\"64\\" rx=\\"14\\"/></svg>"}]}'
            ),
            cost_usd=0.031,
        )
    ready = (await user.get(base)).json()["ideas"]
    assert (ready["status"], ready["cost_usd"], len(ready["items"])) == ("ready", "0.031000", 1)
    idea = ready["items"][0]
    missing = await user.post(f"{base}/logo/ideas/nope")
    assert missing.status_code == 404
    chosen = await user.post(f"{base}/logo/ideas/{idea['id']}")
    assert chosen.status_code == 200, chosen.text
    assert chosen.json()["logo"]["kind"] == "ai"

    [row] = await owner_sql(
        db_urls[1],
        "SELECT app_name, theme_key, logo_kind, logo_media_type FROM project_brands "
        "WHERE project_id = :p",
        {"p": project},
    )
    assert tuple(row) == (None, "slate", "ai", "image/svg+xml")


async def test_another_organizations_brand_is_not_found(
    users: Users,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    owner, project = await org_with_project(users, "owner@brand.test")
    mine = await owner.patch(f"/api/v1/projects/{project}/brand", json={"theme_key": "clinic"})
    assert mine.status_code == 200, mine.text
    stranger = await users.register("stranger@brand.test", "Elsewhere")
    seen = await stranger.get(f"/api/v1/projects/{project}/brand")
    assert seen.status_code == 404
    changed = await stranger.patch(f"/api/v1/projects/{project}/brand", json={"theme_key": "ocean"})
    assert changed.status_code == 404
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=stranger.org_id):
        # Row-level security: the other organization's brand is invisible, not just refused.
        assert (await service.get(s, UUID(str(project)))).stored is False
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=owner.org_id):
        assert (await service.get(s, UUID(str(project)))).theme_key == "clinic"


async def test_own_colours_and_highlights_are_saved_previewed_and_reset(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project = await org_with_project(users, "colours@look.test")
    base = f"/api/v1/projects/{project}/brand"
    await owner_sql(
        db_urls[1],
        "INSERT INTO project_scopes (id, organization_id, project_id, version, status, domain, "
        "modules) VALUES (gen_random_uuid(), :o, :p, 1, 'proposed', 'LMS', CAST(:m AS jsonb))",
        {
            "o": user.org_id,
            "p": project,
            "m": '[{"key": "auth", "name": "Authentication", "release": 1},'
            ' {"key": "courses", "name": "Courses & Enrollment", "release": 1},'
            ' {"key": "exams", "name": "Exams & Grading", "release": 2}]',
        },
    )
    fresh = (await user.get(base)).json()
    assert fresh["colors"] is None
    assert fresh["highlights"] == ["Courses & Enrollment", "Exams & Grading"]
    assert fresh["highlights_set"] is False
    assert fresh["effective"]["key"] == fresh["theme_key"]
    assert {p["key"] for p in fresh["font_pairings"]} >= {"inter", "plex", "serif-lexend"}

    # A preview changes nothing; a pale colour comes back darkened until it reads.
    preview = await user.post(
        f"{base}/preview-theme",
        json={"theme_key": "scholar", "colors": {"primary": "#FFD54F", "sidebar": "brand"}},
    )
    assert preview.status_code == 200, preview.text
    shown = preview.json()
    assert shown["name"] == "Royal Scholar, your colours"
    assert shown["light"]["primary"] != "#ffd54f"
    assert shown["light"]["sidebar_bg"] == shown["light"]["hero_from"]
    assert (await user.get(base)).json()["colors"] is None
    bad = await user.post(
        f"{base}/preview-theme", json={"theme_key": "scholar", "colors": {"primary": "gold"}}
    )
    assert bad.status_code == 422

    saved = await user.patch(
        base,
        json={
            "theme_key": "scholar",
            "colors": {
                "primary": "#0F766E",
                "sidebar": "dark",
                "corners": "sharp",
                "fonts": "plex",
            },
            "highlights": ["  Courses  for every class ", "", "Exams that grade themselves"],
        },
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["colors"] == {
        "primary": "#0f766e",
        "accent": None,
        "sidebar": "dark",
        "corners": "sharp",
        "fonts": "plex",
    }
    assert body["effective"]["light"]["primary"] == "#0f766e"
    assert (body["effective"]["radius"], body["effective"]["heading"]["label"]) == (
        4,
        "IBM Plex Sans",
    )
    assert body["highlights"] == ["Courses for every class", "Exams that grade themselves"]
    assert body["highlights_set"] is True
    # The monogram wears the colours too.
    logo = await user.get(body["logo"]["url"])
    assert f'fill="{body["effective"]["light"]["hero_from"]}"' in logo.text
    unknown = await user.patch(base, json={"colors": {"primary": "#123456", "fonts": "comic-sans"}})
    assert unknown.status_code == 422
    assert "pairings" in unknown.text

    reset = (await user.patch(base, json={"colors": None, "highlights": None})).json()
    assert (reset["colors"], reset["highlights_set"]) == (None, False)
    assert reset["highlights"] == ["Courses & Enrollment", "Exams & Grading"]
    [row] = await owner_sql(
        db_urls[1], "SELECT custom::text FROM project_brands WHERE project_id = :p", {"p": project}
    )
    assert row[0] == "{}"


async def test_a_ui_style_is_chosen_previewed_and_reset(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project = await org_with_project(users, "styles@look.test")
    base = f"/api/v1/projects/{project}/brand"

    # Nothing chosen: minimalism, the kit's own look; the catalog has every style.
    fresh = (await user.get(base)).json()
    assert (fresh["style_key"], fresh["style_chosen"]) == ("minimalism", False)
    assert len(fresh["styles"]) == 10
    approximate = {s["key"] for s in fresh["styles"] if s["approximate"]}
    assert approximate == {"liquid-glass", "spatial"}

    # The previews' CSS: the kit's components and each style's layer, scoped.
    previews = await user.get(f"{base}/styles")
    assert previews.status_code == 200, previews.text
    shown = previews.json()
    assert ".ui-style-preview .card {" in shown["base_css"]
    by_key = {s["key"]: s for s in shown["styles"]}
    assert by_key["minimalism"]["css"].startswith(".ui-style-preview[data-style='minimalism']")
    assert by_key["glassmorphism"]["css"].startswith(
        ".ui-style-preview[data-style='glassmorphism']"
    )
    assert by_key["spatial"]["approximate"] is True

    chosen = await user.patch(base, json={"style_key": "glassmorphism"})
    assert chosen.status_code == 200, chosen.text
    assert (chosen.json()["style_key"], chosen.json()["style_chosen"]) == ("glassmorphism", True)
    # The theme and the person's colours are untouched by a style.
    assert chosen.json()["theme_key"] == fresh["theme_key"]
    unknown = await user.patch(base, json={"style_key": "skeuo-retro"})
    assert unknown.status_code == 422
    assert "no UI style 'skeuo-retro'" in unknown.text
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        worn = await service.look(s, UUID(str(project)))
    assert (worn.style.key, worn.style_chosen) == ("glassmorphism", True)

    # Other fields leave the style as it is; null goes back to minimalism.
    named = (await user.patch(base, json={"app_name": "Glassy"})).json()
    assert named["style_key"] == "glassmorphism"
    reset = (await user.patch(base, json={"style_key": None})).json()
    assert (reset["style_key"], reset["style_chosen"]) == ("minimalism", False)
    [row] = await owner_sql(
        db_urls[1], "SELECT custom::text FROM project_brands WHERE project_id = :p", {"p": project}
    )
    assert row[0] == "{}"

    stranger = await users.register("stranger@styles.test", "Elsewhere")
    assert (await stranger.get(f"{base}/styles")).status_code == 404
    refused = await stranger.patch(base, json={"style_key": "brutalism"})
    assert refused.status_code == 404

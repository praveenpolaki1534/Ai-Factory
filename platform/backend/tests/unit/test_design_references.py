"""Design references: a project built from a Figma design or screenshots looks like them."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from aifp.adapters import kits
from aifp.brand import look, styles, themes
from aifp.documents import design_references as references
from aifp.documents import figma
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.tools import design_map, design_tools
from aifp.tools.specs import DesignViewIn

FLIX = (
    "https://www.figma.com/proto/o6e1u3ZRyhIux9g2jrt0aK/Flix-Product-Intelligence-Lab-%E2%80%94-"
    "Approach-2--Guided-Split-Workspace-?node-id=41-1977&t=StyX1wVTExJzK2wY-1&scaling=min-zoom"
    "&content-scaling=fixed&page-id=37%3A193&starting-point-node-id=39%3A439&show-proto-sidebar=1"
)


def test_a_figma_prototype_link_names_its_file_frame_and_page() -> None:
    ref = references.figma_ref(FLIX)
    assert ref is not None
    assert ref.file_key == "o6e1u3ZRyhIux9g2jrt0aK"
    assert ref.node_id == "41:1977"  # the frame the link opens, in the API's form
    assert ref.page_id == "37:193"
    assert "Guided Split Workspace" in ref.title


@pytest.mark.parametrize(
    ("url", "key", "node"),
    [
        ("https://www.figma.com/design/AbCdEfGhIjKlMn/Shop?node-id=1-2", "AbCdEfGhIjKlMn", "1:2"),
        ("https://figma.com/file/AbCdEfGhIjKlMn/Shop", "AbCdEfGhIjKlMn", None),
        (
            "https://www.figma.com/design/AbCdEfGhIjKlMn/branch/ZyXwVuTsRqPoNm/Shop?node-id=3-4",
            "ZyXwVuTsRqPoNm",
            "3:4",
        ),
        (
            "https://www.figma.com/proto/AbCdEfGhIjKlMn/Shop?starting-point-node-id=5%3A6",
            "AbCdEfGhIjKlMn",
            "5:6",
        ),
    ],
)
def test_figma_links_of_every_kind_are_understood(url: str, key: str, node: str | None) -> None:
    ref = references.figma_ref(url)
    assert ref is not None
    assert (ref.file_key, ref.node_id) == (key, node)


@pytest.mark.parametrize(
    "url",
    [
        "http://www.figma.com/file/AbCdEfGhIjKlMn/Shop",  # not https
        "https://www.figma.com.evil.example/file/AbCdEfGhIjKlMn/Shop",
        "https://www.figma.com/community/file/123",
        "https://dribbble.com/shots/1",
    ],
)
def test_other_links_are_not_figma_designs(url: str) -> None:
    assert references.figma_ref(url) is None


def test_the_new_project_page_references_and_any_figma_link_are_found() -> None:
    description = (
        "A lab for product content.\n\nSee https://example.com/docs for the API.\n\n"
        "## Design references\n\n- https://dribbble.com/shots/1.\n- " + FLIX + "\n\n"
        "## Notes\n\nAlso https://www.figma.com/design/AbCdEfGhIjKlMn/Admin?node-id=1-2 and "
        "https://example.com/other"
    )
    found = references.links(description)
    # Links outside the section are references only when they are Figma designs.
    assert found == [
        "https://dribbble.com/shots/1",
        FLIX,
        "https://www.figma.com/design/AbCdEfGhIjKlMn/Admin?node-id=1-2",
    ]
    assert references.links("An app with no references. https://example.com") == []
    assert references.links(None) == []


def test_references_list_links_then_screenshots() -> None:
    shot = uuid4()
    refs = references.of(
        "## Design references\n\n- " + FLIX + "\n- https://linear.app/features",
        [(shot, "dashboard.png", "image/png")],
    )
    assert [r.kind for r in refs.items] == ["figma", "link", "image"]
    assert refs.items[0].label.startswith("Figma: ")
    assert refs.items[1].label == "linear.app/features"
    assert refs.items[2].document_id == shot
    assert len(refs.figma) == 1
    assert not references.of(None, [])


def test_a_prototype_link_keeps_the_screen_its_flow_starts_on() -> None:
    ref = references.figma_ref(FLIX)
    assert ref is not None
    assert ref.node_id == "41:1977"
    assert ref.start_id == "39:439"


def test_the_brief_puts_the_references_before_the_platform_look() -> None:
    refs = references.of("## Design references\n\n- " + FLIX, [])
    readable = references.brief(refs, figma_readable=True)
    assert "the platform's default theme and UI style do not apply" in readable
    assert "Figma file o6e1u3ZRyhIux9g2jrt0aK, frame 41:1977" in readable
    assert "design.view" in readable
    assert "Build all of its screens" in readable
    assert "cannot be opened here" not in readable
    blind = references.brief(refs, figma_readable=False)
    assert "cannot be opened here" in blind
    assert "Look at them with design.view" not in blind
    # A role without the tool is not told to call it; a screenshot is viewable without Figma.
    shot = references.of(None, [(uuid4(), "home.png", "image/png")])
    assert "design.view" in references.brief(shot, figma_readable=False)
    assert "Look at them" not in references.brief(shot, figma_readable=True, viewer=False)


def test_the_kit_takes_no_ui_style_when_the_references_decide_the_look() -> None:
    theme = themes.get("clinic")
    worn = look.Look(
        "Flix",
        "Lab.",
        theme,
        True,
        b"<svg/>",
        "image/svg+xml",
        "monogram",
        style=styles.BY_KEY["glassmorphism"],
        style_chosen=True,
    )
    kit = kits.load(kits.FASTAPI_REACT)
    assert kit is not None
    values = kits.variables("Flix", "Lab.", ["Analyst"], logo_path=worn.logo_path)
    styled = look.apply(kits.render(kit, values), worn)
    plain = look.apply(kits.render(kit, values), worn, follows_references=True)
    assert b"Glassmorphism" in styled[styles.STYLE_FILE]
    assert plain[styles.STYLE_FILE] == look.REFERENCES_STYLE.encode()
    assert b"Glassmorphism" not in plain["frontend/src/styles/fonts.ts"]


def test_the_tool_input_takes_a_reference_and_a_frame() -> None:
    assert DesignViewIn.model_validate({}).reference is None
    assert DesignViewIn.model_validate({"reference": 1, "node_id": "41-1977"}).node_id == "41:1977"
    with pytest.raises(ValidationError):
        DesignViewIn.model_validate({"node_id": "41:1977"})  # a frame of which reference?
    with pytest.raises(ValidationError):
        DesignViewIn.model_validate({"reference": 1, "node_id": "../x"})
    follow = DesignViewIn.model_validate({"reference": 1, "follow": "Continue"})
    assert follow.follow == "Continue"
    with pytest.raises(ValidationError):
        DesignViewIn.model_validate({"follow": "Continue"})  # a link on which reference?


NODE = {
    "id": "41:1977",
    "name": "Workspace",
    "type": "FRAME",
    "absoluteBoundingBox": {"x": 0, "y": 0, "width": 1440, "height": 900},
    "layoutMode": "HORIZONTAL",
    "itemSpacing": 24,
    "paddingTop": 16,
    "paddingRight": 16,
    "paddingBottom": 16,
    "paddingLeft": 16,
    "fills": [{"type": "SOLID", "color": {"r": 0.96, "g": 0.97, "b": 0.98, "a": 1}}],
    "children": [
        {
            "id": "41:2000",
            "name": "Step rail",
            "type": "FRAME",
            "cornerRadius": 12,
            "absoluteBoundingBox": {"x": 0, "y": 0, "width": 280, "height": 900},
            "fills": [{"type": "SOLID", "color": {"r": 0.05, "g": 0.46, "b": 0.43, "a": 1}}],
            "effects": [{"type": "DROP_SHADOW", "visible": True}],
            "children": [
                {
                    "id": "41:2001",
                    "name": "Title",
                    "type": "TEXT",
                    "characters": "Guided   workspace",
                    "style": {"fontFamily": "Inter", "fontWeight": 600, "fontSize": 20},
                    "fills": [{"type": "SOLID", "color": {"r": 1, "g": 1, "b": 1, "a": 1}}],
                },
                {"id": "41:2002", "name": "Hidden", "type": "FRAME", "visible": False},
            ],
        }
    ],
}


def test_a_frame_outline_carries_its_layout_colours_and_type() -> None:
    out = figma.outline(NODE)
    lines = out["layers"].splitlines()
    assert lines[0].startswith('frame "Workspace" · 1440x900 · auto-layout horizontal gap 24')
    assert "fill #f5f7fa" in lines[0]
    assert "radius 12" in lines[1]
    assert "drop shadow" in lines[1]
    assert "Inter 600 20px: 'Guided workspace'" in lines[2]
    assert "Hidden" not in out["layers"]
    assert out["palette"][:3] == ["#f5f7fa", "#0d756e", "#ffffff"]
    assert out["type_styles"] == ["Inter 600 20px"]
    assert out["layers_cut"] is False


async def test_figma_lists_frames_reads_a_node_and_renders_it_small() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path == "/v1/files/KEYKEYKEYKEY":
            return httpx.Response(
                200,
                json={
                    "name": "Flix",
                    "document": {
                        "children": [
                            {
                                "id": "37:193",
                                "name": "Approach 2",
                                "type": "CANVAS",
                                "children": [NODE, {"id": "9:9", "type": "VECTOR", "name": "x"}],
                            }
                        ]
                    },
                },
            )
        if path == "/v1/files/KEYKEYKEYKEY/nodes":
            return httpx.Response(200, json={"nodes": {"41:1977": {"document": NODE}}})
        if path == "/v1/images/KEYKEYKEYKEY":
            return httpx.Response(
                200, json={"err": None, "images": {"41:1977": "https://s3.example/render.png"}}
            )
        if request.url.host == "s3.example":
            return httpx.Response(200, content=b"\x89PNG....")
        return httpx.Response(404)

    client = figma.Figma("figd_secret", transport=httpx.MockTransport(answer))
    frames = await client.frames("KEYKEYKEYKEY")
    assert frames.name == "Flix"
    assert [(f.node_id, f.name, f.width) for f in frames.pages[0].frames] == [
        ("41:1977", "Workspace", 1440)
    ]
    node = await client.node("KEYKEYKEYKEY", "41:1977")
    assert node["name"] == "Workspace"
    png = await client.render("KEYKEYKEYKEY", "41:1977", node)
    assert png.startswith(b"\x89PNG")
    images = next(r for r in seen if r.url.path.startswith("/v1/images/"))
    assert images.url.params["scale"] == str(round(1600 / 1440, 3))  # long edge to 1600 px
    # The sign-in's token goes to Figma's API only, as a bearer token; never to the rendered
    # image's host.
    assert all(
        r.headers.get("Authorization") == "Bearer figd_secret"
        for r in seen
        if r.url.host == "api.figma.com"
    )
    assert "Authorization" not in next(r for r in seen if r.url.host == "s3.example").headers
    assert all("figd_secret" not in str(r.url) for r in seen)


@pytest.mark.parametrize(("status", "words"), [(403, "refused the token"), (404, "no such file")])
async def test_figma_refusals_say_what_to_check(status: int, words: str) -> None:
    client = figma.Figma(
        "t", transport=httpx.MockTransport(lambda _: httpx.Response(status, text="secret body"))
    )
    with pytest.raises(figma.FigmaError) as raised:
        await client.frames("KEYKEYKEYKEY")
    assert words in raised.value.message
    assert "secret body" not in raised.value.message


async def test_a_frame_figma_cannot_render_is_an_error() -> None:
    body = json.dumps({"err": None, "images": {"1:2": None}})
    client = figma.Figma(
        "t", transport=httpx.MockTransport(lambda _: httpx.Response(200, content=body))
    )
    with pytest.raises(figma.FigmaError, match="rendered nothing"):
        await client.render("KEYKEYKEYKEY", "1:2", None)


class _Access(design_tools.DesignAccess):
    """design.view's access with the project's references given, not read from a database."""

    refs = references.References()

    async def references(self) -> references.References:
        return self.refs

    async def _image(self, document_id: object) -> bytes:
        return b"\x89PNG shot"


def _access(refs: references.References, client: figma.Figma | None) -> _Access:
    access = _Access(sessions=None, org_id=uuid4(), project_id=uuid4(), figma=client)  # type: ignore[arg-type]
    access.refs = refs
    return access


def _figma() -> figma.Figma:
    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/nodes"):
            return httpx.Response(200, json={"nodes": {"41:1977": {"document": NODE}}})
        if request.url.path.startswith("/v1/images/"):
            return httpx.Response(200, json={"images": {"41:1977": "https://s3.example/a.png"}})
        if request.url.host == "s3.example":
            return httpx.Response(200, content=b"\x89PNG frame")
        return httpx.Response(200, json={"name": "Flix", "document": {"children": []}})

    return figma.Figma("t", transport=httpx.MockTransport(answer))


async def test_design_view_shows_a_figma_frame_with_its_layers_up_to_the_limit() -> None:
    design_tools._CACHE.items.clear()
    access = _access(references.of("## Design references\n\n- " + FLIX, []), _figma())
    content, picture = await access.view(1, None, vision=True)
    assert content["node_id"] == "41:1977"  # the frame the link opens
    assert content["name"] == "Workspace"
    assert content["untrusted"] is True
    assert "Step rail" in content["layers"]
    assert picture == ("image/png", b"\x89PNG frame")
    assert content["picture"] == {"shown": True, "left": design_tools.MAX_PICTURES - 1}
    access.pictures = design_tools.MAX_PICTURES
    content, picture = await access.view(1, None, vision=True)
    assert picture is None
    assert "layers" in content  # past the allowance the layers still come


async def test_design_view_without_vision_or_token_says_why() -> None:
    design_tools._CACHE.items.clear()
    refs = references.of(
        "## Design references\n\n- " + FLIX + "\n- https://linear.app",
        [(uuid4(), "home.png", "image/png")],
    )
    blind = _access(refs, _figma())
    content, picture = await blind.view(1, None, vision=False)
    assert picture is None
    assert "does not read images" in content["picture"]["note"]
    _, image = await blind.view(3, None, vision=True)
    assert image == ("image/png", b"\x89PNG shot")
    with pytest.raises(design_tools.DesignError, match="site link"):
        await blind.view(2, None, vision=True)
    with pytest.raises(design_tools.DesignError, match="has 3 design references"):
        await blind.view(4, None, vision=True)
    tokenless = _access(refs, None)
    with pytest.raises(design_tools.DesignError, match="cannot be opened here"):
        await tokenless.view(1, None, vision=True)
    listed = await tokenless.listing()
    assert [r["kind"] for r in listed["references"]] == ["figma", "link", "image"]
    assert "cannot be opened here" in listed["references"][0]["note"]


SCREEN: dict[str, object] = {
    "ok": True,
    "error": None,
    "node_id": "40-893",
    "name": "V3 · Step 2 · Content",
    "outline": "- V3 · Step 2 · Content\n  - text: Choose what the model may read\n"
    '  - link "3 Insights"',
    "links": ["3 Insights", "Approve 5 sections"],
    "flows": ["V3 · 6-step evaluation"],
    "followed": "Continue with this product",
    "picture": {"type": "image/jpeg", "data": "/9j/c2NyZWVu"},
}


class _Viewer:
    """The runner's design companion: what it was asked, and a fixed answer."""

    def __init__(self, answer: dict[str, object] | None) -> None:
        self.answer = answer
        self.calls: list[dict[str, object]] = []

    async def __call__(self, **kwargs: object) -> dict[str, object] | None:
        self.calls.append(kwargs)
        return self.answer


class _Store:
    """An object store holding one stored map."""

    def __init__(self, found: dict[str, object] | None) -> None:
        self.found = found

    async def exists(self, key: str) -> bool:
        return self.found is not None

    async def read_head(self, key: str, max_bytes: int) -> bytes:
        return json.dumps(self.found).encode()


async def test_a_public_prototype_screen_opens_without_a_figma_sign_in() -> None:
    design_tools._CACHE.items.clear()
    viewer = _Viewer(SCREEN)
    access = _access(references.of("## Design references\n\n- " + FLIX, []), None)
    access.viewer = viewer
    content, picture = await access.view(1, None, vision=True, follow="Continue with this product")
    # The frame the link opens, then the link the agent named, in the runner's viewer.
    assert viewer.calls == [
        {
            "file_key": "o6e1u3ZRyhIux9g2jrt0aK",
            "mode": "frame",
            "node_id": "41-1977",
            "follow": "Continue with this product",
            "timeout_s": design_tools.VIEW_TIMEOUT_S,
        }
    ]
    assert content["node_id"] == "40:893"
    assert content["name"] == "V3 · Step 2 · Content"
    assert "Choose what the model may read" in content["outline"]
    assert content["links"] == ["3 Insights", "Approve 5 sections"]
    assert content["followed"] == "Continue with this product"
    assert content["untrusted"] is True
    assert picture == ("image/jpeg", b"\xff\xd8\xffscreen")
    # The same screen again comes from the worker's cache, not the runner.
    await access.view(1, None, vision=True, follow="Continue with this product")
    assert len(viewer.calls) == 1
    # A screen the viewer could not open says why.
    access.viewer = _Viewer({"ok": False, "error": "no link on this screen is named like that"})
    with pytest.raises(design_tools.DesignError, match="no link on this screen"):
        await access.view(1, "40:457", vision=True, follow="Nowhere")


async def test_the_prototype_screens_are_listed_from_its_map_or_mapped_first() -> None:
    queued: list[str] = []

    class _Mapping(_Access):
        async def _queue_map(self, ref: references.FigmaRef) -> None:
            queued.append(f"{ref.file_key}:{ref.start_id}")

    refs = references.of("## Design references\n\n- " + FLIX, [])
    access = _Mapping(sessions=None, org_id=uuid4(), project_id=uuid4(), figma=None)  # type: ignore[arg-type]
    access.refs = refs
    access.viewer = _Viewer(dict(SCREEN))
    access.store = _Store(None)  # type: ignore[assignment]
    listed = await access.listing()
    assert "being mapped" in listed["references"][0]["note"]
    assert queued == ["o6e1u3ZRyhIux9g2jrt0aK:39:439"]  # from the flow's start screen
    access.store = _Store(  # type: ignore[assignment]
        {
            "file_key": "o6e1u3ZRyhIux9g2jrt0aK",
            "start": "39-439",
            "flows": [{"name": "V3 · 6-step evaluation", "node_id": "40-457"}],
            "frames": [
                {
                    "node_id": "39-439",
                    "name": "V3 · Dashboard",
                    "text": "Dashboard",
                    "links": [{"label": "Evaluate a product", "to": "40-457"}],
                },
                {"node_id": "40-457", "name": "V3 · Step 1 · Source", "text": "", "links": []},
            ],
            "complete": True,
        }
    )
    prototype = (await access.listing())["references"][0]["prototype"]
    assert prototype["screens"][0] == {
        "node_id": "39:439",
        "name": "V3 · Dashboard",
        "links": ["Evaluate a product -> 40:457"],
    }
    assert prototype["flows"] == [{"name": "V3 · 6-step evaluation", "node_id": "40:457"}]
    assert prototype["complete"] is True
    access.store = _Store({"file_key": "x", "error": "the prototype is not shared"})  # type: ignore[assignment]
    assert (await access.listing())["references"][0]["error"] == "the prototype is not shared"


async def test_the_map_job_keeps_the_runners_answer_in_the_project(tmp_path: Path) -> None:
    kept: dict[str, bytes] = {}

    class _Written:
        async def put_file(self, key: str, source: Path, *, content_type: str) -> None:
            kept[key] = await asyncio.to_thread(source.read_bytes)

    class _Client:
        def __init__(self) -> None:
            self.asked: dict[str, object] = {}

        async def design_view(self, **kwargs: object) -> dict[str, object]:
            self.asked = kwargs
            return {
                "ok": True,
                "start": "39-439",
                "flows": [{"name": "Main", "node_id": "39-439"}],
                "frames": [
                    {
                        "node_id": "39-439",
                        "name": "V3 · Dashboard",
                        "text": "x" * 2000,
                        "links": [
                            {"label": "Reports", "to": "154-2538"},
                            {"label": "", "to": None},
                        ],
                    },
                    {"name": "no node id"},
                ],
                "complete": True,
            }

    client = _Client()
    org, project = uuid4(), uuid4()
    job = Job(
        id=1,
        organization_id=org,
        queue="ingestion",
        job_type=design_map.MAP_JOB,
        payload={
            "project_id": str(project),
            "file_key": "o6e1u3ZRyhIux9g2jrt0aK",
            "node_id": "39:439",
        },
        attempts=1,
        max_attempts=2,
        lost_count=0,
    )
    ctx = JobContext(
        app_sessions=None,  # type: ignore[arg-type]
        services={"object_store": _Written(), "sandboxes": SimpleNamespace(client=client)},
    )
    await design_map.design_map(job, ctx)
    assert client.asked["mode"] == "map"
    assert client.asked["node_id"] == "39:439"
    found = json.loads(kept[design_map.key(org, project, "o6e1u3ZRyhIux9g2jrt0aK")])
    assert [f["node_id"] for f in found["frames"]] == ["39-439"]  # one without a node is dropped
    assert found["frames"][0]["links"] == [{"label": "Reports", "to": "154-2538"}]
    assert len(found["frames"][0]["text"]) == 700
    assert found["complete"] is True


def test_the_planner_gets_each_screen_with_its_links_and_a_failed_map_gives_none() -> None:
    found = {
        "frames": [
            {
                "node_id": "39-439",
                "name": "V3 · Dashboard",
                "text": "Dashboard",
                "links": [
                    {"label": "Reports", "to": "154-2538"},
                    {"label": "Reports", "to": "154-2538"},
                    {"label": "", "to": "40-457"},
                ],
            }
        ]
    }
    assert design_map.plan_screens(found) == [
        {
            "node_id": "39:439",
            "name": "V3 · Dashboard",
            "links": ["Reports -> 154:2538"],
            "text": "Dashboard",
        }
    ]
    assert design_map.plan_screens({"error": "not shared"}) == []


async def test_a_map_the_runner_cannot_make_is_kept_as_an_error() -> None:
    kept: dict[str, bytes] = {}

    class _Written:
        async def put_file(self, key: str, source: Path, *, content_type: str) -> None:
            kept[key] = await asyncio.to_thread(source.read_bytes)

    class _Broken:
        async def design_view(self, **kwargs: object) -> dict[str, object]:
            raise RuntimeError("runner down")

    org, project = uuid4(), uuid4()
    job = Job(
        id=2,
        organization_id=org,
        queue="ingestion",
        job_type=design_map.MAP_JOB,
        payload={"project_id": str(project), "file_key": "o6e1u3ZRyhIux9g2jrt0aK"},
        attempts=1,
        max_attempts=2,
        lost_count=0,
    )
    ctx = JobContext(
        app_sessions=None,  # type: ignore[arg-type]
        services={"object_store": _Written(), "sandboxes": SimpleNamespace(client=_Broken())},
    )
    await design_map.design_map(job, ctx)
    found = json.loads(kept[design_map.key(org, project, "o6e1u3ZRyhIux9g2jrt0aK")])
    assert found["error"] == "the design viewer failed: RuntimeError"

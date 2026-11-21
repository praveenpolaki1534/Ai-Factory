"""The application knowledge base (17 §4, FR-EXT-05/06): discovery for any stack, the UI scan,
the module map, declared routes, the nine documents and the memory summaries. Run on the
starter kit (React + FastAPI, no AppModel) and the Laravel fixture (an AppModel)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aifp.knowledge import discovery, endpoints, frontend, modules, service
from aifp.knowledge import documents as docs

PLATFORM = Path(__file__).resolve().parents[3]
KIT = PLATFORM / "kits" / "fastapi-react"
LARAVEL = PLATFORM / "fixtures" / "laravel-mini"


def listing(root: Path) -> list[tuple[str, int]]:
    return [
        (p.relative_to(root).as_posix(), p.stat().st_size) for p in root.rglob("*") if p.is_file()
    ]


def reader(root: Path, seen: list[str] | None = None) -> Any:
    def read(rel: str) -> str | None:
        if seen is not None:
            seen.append(rel)
        path = root / rel
        return path.read_text("utf-8", errors="replace") if path.is_file() else None

    return read


def build(root: Path) -> dict[str, Any]:
    return service.scan(
        root, listing(root), [], root.name, "c0ffee" * 7, "2026-11-21T10:00:00+00:00"
    )


@pytest.fixture(scope="module")
def kit() -> dict[str, Any]:
    return build(KIT)


@pytest.fixture(scope="module")
def laravel() -> dict[str, Any]:
    return build(LARAVEL)


def test_discovery_reads_the_stack_of_a_full_stack_application() -> None:
    found = discovery.discover(listing(KIT), reader(KIT))
    frameworks = {(f["name"], f["layer"]) for f in found["frameworks"]}
    assert {("React", "frontend"), ("FastAPI", "backend")} <= frameworks
    react = next(f for f in found["frameworks"] if f["name"] == "React")
    assert react["version"].startswith("^18")
    assert react["evidence"] == ["frontend/package.json: react ^18.3.1"]
    roots = {r["path"]: r for r in found["roots"]}
    assert roots["frontend"]["kind"] == "frontend"
    assert roots["."]["kind"] == "backend"
    assert found["monorepo"] is True
    names = {
        key: {x["name"] for x in found[key]} for key in ("build_tools", "tests", "quality_tools")
    }
    assert "Vite" in names["build_tools"]
    assert {"pytest", "Vitest"} <= names["tests"]
    assert {"ESLint", "TypeScript", "Ruff"} <= names["quality_tools"]
    assert "PostgreSQL" in {x["name"] for x in found["databases"]}
    assert "npm" in found["package_managers"]
    assert {"path": "migrations", "files": len(list((KIT / "migrations").rglob("*.*")))} in found[
        "migrations"
    ] or any(m["path"] == "migrations" for m in found["migrations"])
    npm = next(s for s in found["scripts"] if s["file"] == "frontend/package.json")
    assert {"dev", "build", "test", "lint"} <= set(npm["names"])
    assert found["languages"][0]["name"] in {"TypeScript", "Python"}


def test_discovery_never_reads_a_real_env_file_and_keeps_only_variable_names(
    tmp_path: Path,
) -> None:
    (tmp_path / "package.json").write_text(
        '{"dependencies": {"express": "^4.19.0", "stripe": "^14"}}'
    )
    (tmp_path / ".env").write_text("STRIPE_SECRET_KEY=sk_live_do_not_read\n")
    (tmp_path / ".env.example").write_text("STRIPE_SECRET_KEY=\nDATABASE_URL=postgres://x\n")
    (tmp_path / "node_modules" / "left").mkdir(parents=True)
    (tmp_path / "node_modules" / "left" / "index.js").write_text("x")
    seen: list[str] = []
    found = discovery.discover(listing(tmp_path), reader(tmp_path, seen))
    assert ".env" not in seen
    assert found["env_keys"] == ["STRIPE_SECRET_KEY", "DATABASE_URL"]
    assert "sk_live" not in repr(found)
    assert {"Express"} == {f["name"] for f in found["frameworks"]}
    assert {"Stripe"} == {s["name"] for s in found["services"]}
    assert found["left_out"] == {"node_modules": 1}
    assert not service.wanted(".env", 10)
    assert not service.wanted("frontend/.env.production", 10)
    assert service.wanted(".env.example", 10)
    assert not service.wanted("node_modules/react/index.js", 10)
    assert service.wanted("src/styles/tokens.css", 10)
    assert service.wanted("src/App.vue", 10)


def test_the_ui_scan_finds_the_components_people_reuse_and_the_tokens() -> None:
    found = discovery.discover(listing(KIT), reader(KIT))
    ui = frontend.scan(KIT, found["npm"])
    names = {lib["name"] for lib in ui["libraries"]}
    assert {"Lucide icons", "React Router", "TanStack Query"} <= names
    by_name = {c["name"]: c for c in ui["components"]}
    assert by_name["Button"]["path"] == "frontend/src/components/Button.tsx"
    assert by_name["Button"]["used_by"] >= 3
    assert by_name["Button"]["shared"] is True
    assert ui["components"][0]["used_by"] >= ui["components"][-1]["used_by"]  # most used first
    assert any(c["layout"] for c in ui["components"])  # the app shell, nav
    assert ui["token_counts"]["colour"] > 10
    primary = next(t for t in ui["tokens"]["colour"] if t["name"] == "--color-primary")
    assert primary["file"].startswith("frontend/src/styles/")
    assert ui["dark_theme"]
    assert ui["breakpoints"]
    assert "/login" in ui["routes"]
    assert "Plain CSS with custom properties" in ui["styling"]


def test_modules_split_large_directories_and_keep_small_ones_together() -> None:
    paths = [f"backend/app/orders/f{i}.py" for i in range(20)]
    paths += [f"backend/app/users/f{i}.py" for i in range(15)]
    paths += ["backend/app/main.py", "README.py", "scripts/one.py"]
    grouped = modules.group(paths, limit=10)
    assert grouped["backend/app/orders/f1.py"] == "backend/app/orders"
    assert grouped["backend/app/users/f1.py"] == "backend/app/users"
    assert grouped["backend/app/main.py"] == "backend/app"
    assert grouped["README.py"] == "(root)"
    assert grouped["scripts/one.py"] == "scripts"  # too small to split further


def test_the_module_map_resolves_imports_into_dependencies() -> None:
    graph = modules.graph(KIT, [p for p, _ in listing(KIT)])
    by_name = {m["name"]: m for m in graph["modules"]}
    assert graph["edges"] > 50
    # Code only: CSS, YAML and Markdown make no module (styles/ is one for its fonts.ts).
    assert all(set(m["languages"]) <= modules.CODE_LANGUAGES for m in graph["modules"])
    assert not any(name.startswith((".github", "deploy")) for name in by_name)
    hubs = {h["module"] for h in graph["hubs"]}
    assert {"app/core", "app/db"} & hubs
    users = by_name["app/modules/users"]
    assert any(d["module"] in {"app/core", "app/db"} for d in users["depends_on"])
    assert {"sqlalchemy", "react"} <= {e["package"] for e in graph["external"]}
    assert "os" not in {e["package"] for e in graph["external"]}  # standard library


def test_declared_routes_are_read_for_stacks_without_an_appmodel(tmp_path: Path) -> None:
    files = {
        "api/orders.py": (
            '"""Example:\n\n    @router.get("/not-a-route")\n"""\n'
            'router = APIRouter(prefix="/orders")\n\n'
            '@router.get("")\ndef list_orders(): ...\n\n'
            '# @router.delete("/commented")\n'
            '@router.post("/{order_id}/cancel")\ndef cancel(): ...\n'
        ),
        "src/users.controller.ts": (
            "@Controller('users')\nexport class Users {\n  @Get()\n  all() {}\n"
            "  @Post(':id/roles')\n  roles() {}\n}\n"
        ),
        "server/routes.js": "router.get('/health', ok)\n// router.get('/old', gone)\n",
        "Controllers/LeavesController.cs": (
            '[Route("api/[controller]")]\npublic class LeavesController {\n'
            '  [HttpGet("{id}")]\n  public object Get() => null;\n}\n'
        ),
        "src/main/java/HrController.java": (
            '@RequestMapping("/hr")\nclass HrController {\n'
            '  @GetMapping("/staff")\n  void s() {}\n}\n'
        ),
        "cmd/main.go": 'r.GET("/ping", ping)\n',
        "shop/urls.py": 'urlpatterns = [path("products/", views.list)]\n',
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    found = {(r["method"], r["path"]) for r in endpoints.scan(tmp_path)}
    assert {
        ("GET", "/orders"),
        ("POST", "/orders/{order_id}/cancel"),
        ("GET", "/users"),
        ("POST", "/users/:id/roles"),
        ("GET", "/health"),
        ("GET", "/api/leaves/{id}"),
        ("GET", "/hr/staff"),
        ("GET", "/ping"),
        ("ANY", "/products/"),
    } <= found
    assert not {path for _, path in found} & {
        "/not-a-route",
        "/commented",
        "/old",
        "/orders/commented",
    }


def test_the_nine_documents_of_an_application_with_an_appmodel(laravel: dict[str, Any]) -> None:
    documents = laravel["documents"]
    assert list(documents) == list(docs.NAMES)
    assert all(text.startswith("# ") for text in documents.values())
    assert all(
        "Generated by AI Factory from commit `c0ffeec0ffee`" in t for t in documents.values()
    )
    logic = documents["BUSINESS_LOGIC.md"]
    assert "| Create a post | signed-in user | POST /api/posts |" in logic
    assert "$user->id === $post->user_id" in logic
    assert "app/Policies/PostPolicy.php:10-12" in logic
    assert "| POST | /api/posts |" in documents["API_DOCUMENTATION.md"]
    assert "### `posts` (Post)" in documents["DATABASE_SCHEMA.md"]
    assert "Laravel" in documents["PROJECT_OVERVIEW.md"]
    assert laravel["summary"]["detailed_model"] is True
    assert laravel["summary"]["tables"] == 3
    # Same inputs, same bytes.
    assert build(LARAVEL)["documents"] == documents


def test_the_documents_of_an_application_without_an_appmodel(kit: dict[str, Any]) -> None:
    documents = kit["documents"]
    assert "| POST | /auth/login | app/modules/auth/router.py:" in documents["API_DOCUMENTATION.md"]
    assert (
        "| Button | react | frontend/src/components/Button.tsx |"
        in documents["FRONTEND_COMPONENTS.md"]
    )
    design = documents["DESIGN_SYSTEM.md"]
    assert "`--color-primary`" in design
    assert design.index("`#") < design.index("`var(--")  # base values before aliases
    assert "```mermaid" in documents["MODULE_DEPENDENCIES.md"]
    assert "`npm run test`" in documents["DEVELOPMENT_GUIDELINES.md"]
    assert "not one of them yet" in documents["BUSINESS_LOGIC.md"]
    summary = kit["summary"]
    assert summary["kind"] == "full-stack web application"
    assert summary["components"] > 30
    assert summary["endpoints"] >= 10
    assert summary["detailed_model"] is False


def test_the_memory_summaries_fit_the_context_layers(kit: dict[str, Any]) -> None:
    memory = kit["memory"]
    assert len(memory["project_summary"]) <= docs.PROJECT_SUMMARY_CHARS
    assert len(memory["convention"]) <= docs.CONVENTION_CHARS
    assert len(memory["architecture_summary"]) <= docs.ARCHITECTURE_CHARS
    assert "An existing full-stack web application the user imported" in memory["project_summary"]
    assert "Button — frontend/src/components/Button.tsx" in memory["architecture_summary"]
    assert "--color-primary" in memory["architecture_summary"]
    assert "add no new UI library" in memory["convention"]


def test_the_documents_become_the_ai_factory_knowledge_directory(kit: dict[str, Any]) -> None:
    files = service.files(kit)
    assert set(files) == {f".ai-factory/knowledge/{n}" for n in (*docs.NAMES, "README.md")}
    index = files[".ai-factory/knowledge/README.md"].decode()
    assert "- [Design system](DESIGN_SYSTEM.md)" in index

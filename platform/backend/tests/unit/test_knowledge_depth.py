"""The knowledge base in depth (17 §4, FR-EXT-03/07/08; E3): component props and real uses,
the frontend-to-backend map, workflows and role checks for any stack, what changed between two
versions, and how a plan fits into the application."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aifp.knowledge import apimap, fit, frontend, logic, service
from aifp.knowledge import documents as docs

PLATFORM = Path(__file__).resolve().parents[3]
KIT = PLATFORM / "kits" / "fastapi-react"
SPRING = PLATFORM / "fixtures" / "spring-mini"


def listing(root: Path) -> list[tuple[str, int]]:
    return [
        (p.relative_to(root).as_posix(), p.stat().st_size) for p in root.rglob("*") if p.is_file()
    ]


def build(
    root: Path, previous: dict[str, Any] | None = None, commit: str = "c0ffee" * 7
) -> dict[str, Any]:
    return service.scan(
        root, listing(root), [], root.name, commit, "2026-11-21T10:00:00+00:00", previous
    )


@pytest.fixture(scope="module")
def kit() -> dict[str, Any]:
    return build(KIT)


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_props_are_read_for_every_component_stack() -> None:
    react = (
        "type Variant = 'primary' | 'ghost';\n"
        "export interface BadgeProps {\n  tone?: Tone;\n  label: string;\n"
        "  onClose?: () => void;\n}\n"
        "export function Badge({ tone = 'neutral', label, onClose }: BadgeProps) {\n"
        "  return <span />;\n}\n"
    )
    props = frontend.props({"kind": "react", "name": "Badge"}, react)
    assert [(p["name"], p["optional"], p["type"], p.get("default")) for p in props] == [
        ("tone", True, "Tone", "'neutral'"),
        ("label", False, "string", None),
        ("onClose", True, "() => void", None),
    ]
    vue = "<script setup lang='ts'>\ndefineProps<{ title: string; count?: number }>()\n</script>"
    assert [p["name"] for p in frontend.props({"kind": "vue", "name": "X"}, vue)] == [
        "title",
        "count",
    ]
    svelte = "<script>\n  export let size = 'md';\n  export let label: string;\n</script>"
    found = frontend.props({"kind": "svelte", "name": "X"}, svelte)
    assert [(p["name"], p.get("default")) for p in found] == [("size", "'md'"), ("label", None)]
    angular = "@Component({ selector: 'app-card' })\nclass Card {\n  @Input() title!: string;\n}"
    assert frontend.props({"kind": "angular", "name": "card"}, angular)[0]["name"] == "title"
    blade = "@props(['type' => 'info', 'message'])\n<div>{{ $message }}</div>"
    assert [p["name"] for p in frontend.props({"kind": "blade", "name": "alert"}, blade)] == [
        "type",
        "message",
    ]


def test_a_component_example_is_a_real_use_from_another_file() -> None:
    component = {"name": "Input", "tag": "Input", "path": "src/Input.tsx"}
    sources = {
        "src/Input.tsx": "export function Input() { return <input /> }",
        "src/Login.test.tsx": "<Input value='x' />",
        "src/Login.tsx": (
            'const a = 1;\n<Input type="email" onChange={(e) => set(e.target.value)} />'
        ),
    }
    found = frontend.example(component, sources, sources)
    assert found == {
        "file": "src/Login.tsx",
        "line": 2,
        "code": '<Input type="email" onChange={(e) => set(e.target.value)} />',
    }


def test_the_frontend_calls_are_found_and_normalized() -> None:
    sources = {
        "src/api/orders.ts": (
            "// api.get('/not-a-call')\n"
            "export const list = () => api.get<Order[]>('/orders?page=1');\n"
            "export const cancel = (id: string) => api.post(`/orders/${id}/cancel`, {});\n"
            "export const remove = (id: string) =>\n"
            "  fetch(`${API_URL}/orders/${id}`, { method: 'DELETE' });\n"
            "export const me = () => axios.get('https://api.example.com/v1/me');\n"
            "export const raw = () => request('PATCH', '/orders/' + id);\n"
        ),
        "src/api/orders.test.ts": "api.get('/ignored')",
    }
    calls = [(c["method"], c["path"]) for c in frontend.api_calls(sources)]
    assert calls == [
        ("GET", "/orders"),
        ("POST", "/orders/{param}/cancel"),
        ("DELETE", "/orders/{param}"),
        ("GET", "/v1/me"),
        ("PATCH", "/orders"),
    ]


def test_calls_are_linked_to_the_endpoints_that_serve_them() -> None:
    calls = [
        {"file": "src/Orders.tsx", "line": 3, "method": "GET", "path": "/api/v1/orders"},
        {
            "file": "src/Orders.tsx",
            "line": 9,
            "method": "POST",
            "path": "/api/v1/orders/{param}/cancel",
        },
        {"file": "src/Orders.tsx", "line": 12, "method": "GET", "path": "/orders/export"},
        {"file": "src/Old.tsx", "line": 1, "method": "GET", "path": "/legacy"},
    ]
    served = [
        {"method": "GET", "path": "/orders", "source": "app/orders.py:10"},
        {"method": "GET", "path": "/orders/{order_id}", "source": "app/orders.py:20"},
        {"method": "GET", "path": "/orders/export", "source": "app/orders.py:30"},
        {"method": "POST", "path": "/orders/:id/cancel", "source": "app/orders.py:40"},
        {"method": "DELETE", "path": "/orders/{order_id}", "source": "app/orders.py:50"},
    ]
    links = apimap.link(calls, served)
    reached = {
        (c["method"], c["path"]): c["endpoint"] for s in links["screens"] for c in s["calls"]
    }
    assert reached[("GET", "/api/v1/orders")] == "GET /orders"
    assert reached[("POST", "/api/v1/orders/{param}/cancel")] == "POST /orders/:id/cancel"
    # A literal segment beats a parameter.
    assert reached[("GET", "/orders/export")] == "GET /orders/export"
    assert [u["path"] for u in links["unmatched"]] == ["/legacy"]
    assert {(e["method"], e["path"]) for e in links["uncalled"]} == {
        ("GET", "/orders/{order_id}"),
        ("DELETE", "/orders/{order_id}"),
    }
    assert (links["calls"], links["matched"]) == (4, 3)


def test_the_kits_screens_all_reach_its_endpoints(kit: dict[str, Any]) -> None:
    architecture = kit["documents"]["SYSTEM_ARCHITECTURE.md"]
    assert "## Frontend to backend" in architecture
    assert (
        "| frontend/src/features/admin-users/api.ts | PATCH /users/{param} "
        "| PATCH /users/{user_id} |" in architecture
    )
    assert kit["summary"]["frontend_calls"] >= 15
    # The client's own api.delete() is no backend route.
    assert not any("${" in e for e in kit["index"]["endpoints"])


def test_workflows_and_role_checks_are_read_for_any_stack(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "app/models.py": (
                "class LeaveStatus(str, Enum):\n    PENDING = 'pending'\n"
                "    APPROVED = 'approved'\n"
                "    REJECTED = 'rejected'\n\nclass Other:\n    pass\n"
                "Priority = Literal['low', 'high']\nROLES = ('employee', 'manager', 'hr')\n"
            ),
            "app/routes.py": (
                '"""@router.get("/x", dependencies=[require_roles("ghost")])"""\n'
                "@router.post('/x', dependencies=[Depends(require_roles('manager', 'hr'))])\n"
            ),
            "src/types.ts": "export type OrderState = 'draft' | 'placed' | 'shipped';\n",
            "db/0001.sql": "status text CHECK (status IN ('open','closed'))\n",
            "database/migrations/create.php": "$t->enum('stage', ['lead', 'won', 'lost']);\n"
            "Route::middleware('role:admin')->group(fn () => 1);\n",
            "src/main/java/Ticket.java": "public enum TicketStatus { OPEN, IN_PROGRESS, DONE }\n"
            "@PreAuthorize(\"hasRole('AUDITOR')\")\n",
            "Controllers/Pay.cs": '[Authorize(Roles = "Finance")]\npublic class Pay {}\n',
            "middleware/auth.js": "function requireRole(role) { return role }\n",
        },
    )
    found = logic.scan(root)
    workflows = {s["name"]: s["values"] for s in found["workflows"]}
    assert workflows == {
        "LeaveStatus": ["pending", "approved", "rejected"],
        "OrderState": ["draft", "placed", "shipped"],
        "status": ["open", "closed"],
        "stage": ["lead", "won", "lost"],
        "TicketStatus": ["OPEN", "IN_PROGRESS", "DONE"],
    }
    assert {"employee", "manager", "hr", "admin", "AUDITOR", "Finance"} <= set(found["roles"])
    assert "ghost" not in found["roles"]  # an example in a docstring
    assert "role" not in found["roles"]  # a variable, not a role
    assert found["role_checks"]["manager"] == ["app/routes.py:2"]
    steps = logic.transitions(
        [{"method": "POST", "path": "/leaves/{id}/approve", "source": "a.py:1"},
         {"method": "GET", "path": "/leaves", "source": "a.py:2"}]
    )  # fmt: skip
    assert steps == [
        {
            "method": "POST",
            "path": "/leaves/{id}/approve",
            "verb": "approve",
            "entity": "leaves",
            "source": "a.py:1",
        }
    ]


def test_the_business_logic_document_has_the_workflows() -> None:
    spring = build(SPRING)
    logic_doc = spring["documents"]["BUSINESS_LOGIC.md"]
    assert "| AppointmentStatus | BOOKED, CANCELLED, DONE |" in logic_doc
    assert "| cancel | appointments | POST /api/appointments/{id}/cancel |" in logic_doc
    assert "| role | ADMIN |" in logic_doc
    assert spring["summary"]["workflows"] == 1


def test_the_component_catalog_shows_props_and_a_real_use(kit: dict[str, Any]) -> None:
    components = kit["documents"]["FRONTEND_COMPONENTS.md"]
    catalog = components.split("## Component catalog", 1)[1]
    assert "### Button" in catalog
    assert "| `variant` | `ButtonVariant` | no | `'primary'` |" in catalog
    assert "```tsx\n<Button " in catalog
    memory = kit["memory"]["architecture_summary"]
    assert "Button — frontend/src/components/Button.tsx" in memory
    assert "props variant, size" in memory


def test_what_changed_since_the_previous_version(kit: dict[str, Any]) -> None:
    previous = {
        "commit": "b" * 40,
        "index": {
            **kit["index"],
            "endpoints": [*kit["index"]["endpoints"][1:], "GET /legacy"],
            "tables": ["old_table"],
        },
    }
    again = build(KIT, previous=previous, commit="d" * 40)
    changes = again["summary"]["changes"]
    assert changes["endpoints"] == {"added": 1, "removed": 1}
    assert changes["tables"] == {"added": 0, "removed": 1}
    assert again["summary"]["changes_since"] == "b" * 40
    overview = again["documents"]["PROJECT_OVERVIEW.md"]
    assert f"## Changes since commit `{'b' * 12}`" in overview
    assert "- Endpoints: removed `GET /legacy`." in overview
    assert "- Tables: removed `old_table`." in overview
    # No previous version, no changes; the same version, no changes.
    assert kit["summary"]["changes"] is None
    same = build(KIT, previous={"commit": "c0ffee" * 7, "index": kit["index"]})
    assert same["summary"]["changes"] is None


def test_a_plan_is_placed_in_the_application(kit: dict[str, Any]) -> None:
    tasks = [
        {
            "title": "Impact",
            "spec": "",
            "role": "architect",
            "owned_paths": ["docs/architecture/impact-leave.md"],
        },
        {
            "title": "Leave endpoints",
            "spec": "Approve and reject, admin only.",
            "role": "backend_dev",
            "owned_paths": ["app/modules/leaves/**", "app/modules/users/models.py"],
        },
        {
            "title": "Leave requests page",
            "spec": "A table with a form in a modal and a status badge.",
            "role": "frontend_dev",
            "owned_paths": ["frontend/src/features/leaves/**"],
        },
    ]
    placed = fit.fit(kit, tasks, "Add leave requests that managers approve or reject.")
    assert placed["modules"] == [
        {"module": "app/modules/users", "paths": ["app/modules/users/models.py"]}
    ]
    assert placed["new_places"] == [
        "app/modules/leaves/** (in app/modules)",
        "frontend/src/features/leaves/** (in frontend/src)",
    ]
    reuse = {c["name"]: c for c in placed["reuse"]}
    assert {"DataTable", "Modal", "Badge"} <= set(reuse)
    assert reuse["DataTable"]["why"] == "named like what the feature needs"
    assert reuse["Button"]["why"] == "a building block used across the application"
    assert "columns" in reuse["DataTable"]["props"]
    nav = [n["path"] for n in placed["navigation"]]
    assert nav[0] == "frontend/src/layout/AppShell.tsx"
    assert "frontend/src/App.tsx" in nav
    assert any("app/modules/users" in r and "other modules" in r for r in placed["risks"])
    assert placed["roles"] == kit["index"]["roles"]
    # A plan that builds no screens gets no components or navigation.
    backend = fit.fit(kit, tasks[:2], "Add leave requests.")
    assert (backend["reuse"], backend["navigation"], backend["builds_screens"]) == ([], [], False)


def test_the_fit_lists_components_in_use_and_each_place_once() -> None:
    """Found on full-stack-fastapi-template: its route files each export a ``Route``, used by
    none, which a plan under ``frontend/src/routes`` listed to reuse; and its sidebar was both a
    navigation place and a routes file, so it was listed twice."""
    knowledge = {
        "index": {"modules": ["frontend/src/components", "frontend/src/routes"]},
        "catalog": {
            "components": [
                {"name": "Route", "path": "frontend/src/routes/items.tsx", "used_by": 0},
                {"name": "Route", "path": "frontend/src/routes/admin.tsx", "used_by": 0},
                {"name": "RouteBadge", "path": "frontend/src/components/RouteBadge.tsx",
                 "used_by": 2},
            ],
            "navigation": [
                {"path": "frontend/src/components/Sidebar/AppSidebar.tsx", "kind": "sidebar"},
                {"path": "frontend/src/components/Sidebar/AppSidebar.tsx", "kind": "routes"},
                {"path": "frontend/src/routeTree.gen.ts", "kind": "routes"},
            ],
        },
    }  # fmt: skip
    tasks = [{"title": "Filter items by tag on the route", "spec": "", "role": "frontend_dev",
              "owned_paths": ["frontend/src/routes/_layout/items.tsx"]}]  # fmt: skip
    placed = fit.fit(knowledge, tasks, "Tags on items")
    assert [(c["name"], c["used_by"]) for c in placed["reuse"]] == [("RouteBadge", 2)]
    assert [n["path"] for n in placed["navigation"]] == [
        "frontend/src/components/Sidebar/AppSidebar.tsx",
        "frontend/src/routeTree.gen.ts",
    ]


def test_words_match_singulars_and_skip_filler() -> None:
    assert fit.words("Add the employees' categories page") == {
        "employees", "employee", "categories", "category",
    }  # fmt: skip
    assert docs.diff({"tables": ["a"]}, {"tables": ["a", "b"]}, "x" * 40)["kinds"] == {
        "tables": {"added": ["b"], "removed": []}
    }


def test_props_reach_past_the_most_reused_components(monkeypatch: pytest.MonkeyPatch) -> None:
    """E15: every component up to PROPS_FOR gets its props; only the most reused (CATALOG)
    get an example; the document lists the others in a table."""
    from aifp.knowledge import documents, frontend

    monkeypatch.setattr(frontend, "CATALOG", 1)
    monkeypatch.setattr(documents, "CATALOG_LISTED", 1)
    built = build(KIT, commit="e" * 40)
    components = built["documents"]["FRONTEND_COMPONENTS.md"]
    catalog = components.split("## Component catalog", 1)[1]
    assert catalog.count("\n### ") == 2  # the one described, then the table's heading
    others = catalog.split("### Other components and their props", 1)[1]
    assert "| Component | File | Used by | Props |" in others
    rows = [line for line in others.splitlines() if line.startswith("| ") and "`" in line]
    assert rows, "the other components with props are listed"
    assert "```" not in others  # no example for them

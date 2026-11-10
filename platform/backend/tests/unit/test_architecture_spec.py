"""The architect's ``architecture_spec`` (04 §11.2): parsing, module keys and the rendering."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from aifp.requirements.architecture import (
    Architecture,
    ModuleSpec,
    _columns,
    _kind,
    _summary,
    markdown,
    parse,
    slug,
)

SPEC = {
    "style": "modular_monolith",
    "rationale": "One deployable keeps a small shop simple.",
    "stack": {"frontend": "react-vite-ts", "backend": "fastapi", "database": "postgres"},
    "modules": [
        {
            "name": "Orders",
            "responsibility": "Carts and orders.",
            "requirements": ["REQ-0001"],
            "depends_on": ["Catalog"],
            "backend_paths": ["backend/app/orders/**"],
            "frontend_paths": ["frontend/src/features/orders/**"],
        },
        {"name": "Catalog", "backend_paths": ["backend/app/catalog/**"], "surprise": 1},
    ],
    "auth": {"scheme": "session_cookie", "roles": ["admin", "customer"]},
    "data_model": {"entities": [{"name": "Order"}, {"name": "Item"}]},
    "integrations": [{"name": "stripe", "mode": "test"}],
    "nfr_decisions": [{"requirement": "REQ-0040", "decision": "Cache the catalog for 60 s"}],
    "adrs": [{"id": "ADR-P-001", "title": "Sessions over JWT", "path": "docs/adr/0001.md"}],
    "unknown": True,
}


def test_parse_accepts_the_spec_bare_or_wrapped() -> None:
    spec = parse(SPEC)
    assert spec is not None
    assert [m.name for m in spec.modules] == ["Orders", "Catalog"]
    assert parse({"architecture_spec": SPEC}) == spec
    assert parse({"stack": {"backend": "fastapi"}}) is not None
    assert parse({}) is None  # nothing an architecture could be made of
    assert parse({"modules": [{"responsibility": "no name"}]}) is None
    assert parse({"architecture_spec": "text"}) is None
    assert parse(None) is None


def test_module_keys_and_kinds() -> None:
    assert slug("Orders & Carts") == "orders-carts"
    assert slug("  API.v2 ") == "api.v2"
    assert slug("!!!") == "module"
    assert _kind(ModuleSpec(name="a", backend_paths=["b/**"])) == "backend"
    assert _kind(ModuleSpec(name="a", frontend_paths=["f/**"])) == "frontend"
    assert _kind(ModuleSpec(name="a", backend_paths=["b/**"], frontend_paths=["f/**"])) == "shared"
    assert _kind(ModuleSpec(name="a")) == "shared"


def test_markdown_shows_what_a_person_needs() -> None:
    spec = parse(SPEC)
    assert spec is not None
    components, decisions = _columns(spec)
    assert _summary(spec) == "Modular monolith. One deployable keeps a small shop simple."
    assert [c["type"] for c in components] == ["module", "module", "integration"]
    assert [d["type"] for d in decisions] == ["nfr", "adr", "auth"]
    text = markdown(
        Architecture(
            uuid4(),
            2,
            "approved",
            _summary(spec),
            spec.stack,
            components,
            spec.data_model,
            decisions,
            datetime.now(UTC),
            None,
        )
    )
    assert text.startswith("# Architecture v2\n\nModular monolith.")
    for line in (
        "- **backend:** fastapi",
        "### Orders",
        "- Paths: `backend/app/orders/**`, `frontend/src/features/orders/**`",
        "- Depends on: Catalog",
        "- Requirements: REQ-0001",
        "- stripe (test)",
        "Entities: Order, Item",
        "- REQ-0040: Cache the catalog for 60 s",
        "- ADR-P-001: Sessions over JWT",
        "- Authentication: session_cookie",
    ):
        assert line in text, line

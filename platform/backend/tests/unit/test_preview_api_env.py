"""A previewed frontend learns where its backend is (08 §D3): the preview's own origin, where
the gateway sends ``/api`` to the backend. Without it the browser calls whatever address the
app falls back to, such as localhost."""

from __future__ import annotations

from typing import Any, cast

from aifp.preview.service import PreviewManager

PUBLIC = "abcdefghijklmnopqrstuvwxyz"


def manager(origin: bool = True) -> PreviewManager:
    return PreviewManager(
        sessions=cast(Any, None),
        sandboxes=cast(Any, None),
        workspace=cast(Any, None),
        public_origin=(lambda pid: f"http://{pid}.preview.localhost:8201") if origin else None,
    )


def test_the_frontend_gets_the_preview_origin_when_the_backend_runs() -> None:
    ready = [{"name": "backend", "status": "ready", "port": 8000}]
    assert manager()._api_env(PUBLIC, ready) == {
        "VITE_API_URL": f"http://{PUBLIC}.preview.localhost:8201"
    }


def test_no_backend_no_address() -> None:
    failed = [{"name": "backend", "status": "error", "port": 0}]
    assert manager()._api_env(PUBLIC, failed) == {}
    assert manager()._api_env(PUBLIC, []) == {}
    assert manager(origin=False)._api_env(PUBLIC, [{"name": "backend", "status": "ready"}]) == {}

"""Where a preview link lands after the gateway's exchange (13 §2.18): the frontend's `/`, or a
backend's API docs when there is no frontend to show."""

from __future__ import annotations

from aifp.adapters.fastapi import FastAPIAdapter
from aifp.api.v1.preview_access import _host_label, _landing

BACKEND = {"name": "backend", "status": "ready", "docs_path": "/docs"}
FRONTEND = {"name": "frontend", "status": "ready", "docs_path": None}


def test_a_preview_with_a_frontend_opens_on_it() -> None:
    assert _landing([BACKEND, FRONTEND], None) == "/"
    assert _landing([BACKEND, FRONTEND], "frontend") == "/"
    # The backend's own host has nothing in front of it.
    assert _landing([BACKEND, FRONTEND], "backend") == "/docs"


def test_a_backend_alone_opens_on_its_api_docs() -> None:
    assert FastAPIAdapter.docs_path == "/docs"
    assert _landing([BACKEND], None) == "/docs"
    assert _landing([BACKEND, {**FRONTEND, "status": "error"}], None) == "/docs"
    # No docs, or a value that could leave the preview's host: the root.
    assert _landing([{**BACKEND, "docs_path": None}], None) == "/"
    assert _landing([{**BACKEND, "docs_path": "//evil.example"}], None) == "/"
    assert _landing([{**BACKEND, "docs_path": "https://evil.example"}], None) == "/"
    # Records written before docs_path existed.
    assert _landing([{"name": "backend", "status": "ready"}], None) == "/"
    assert _landing([], None) == "/"


def test_a_frontend_with_a_backend_opens_on_the_previews_own_host() -> None:
    # There `/api` reaches the backend; on `<id>--frontend` the application's API calls fail.
    assert _host_label("abc", "frontend", {"frontend", "backend"}) == "abc"
    assert _host_label("abc", "frontend", {"frontend"}) == "abc--frontend"
    assert _host_label("abc", "backend", {"frontend", "backend"}) == "abc--backend"
    assert _host_label("abc", None, {"backend"}) == "abc"

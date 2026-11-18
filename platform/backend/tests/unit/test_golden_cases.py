"""Golden cases from the AppModel (15 §5.8, static) and their replay (15 §5.9): the responses
the extractors read, the cases built from them, the comparison, and the replay script against a
live FastAPI target that gets some of them wrong."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from aifp.analysis import aspnet, laravel
from aifp.gates import equivalence
from aifp.migration import golden

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


@pytest.fixture(scope="module")
def laravel_model() -> dict[str, Any]:
    return laravel.extract(FIXTURES / "laravel-mini")


@pytest.fixture(scope="module")
def dotnet_model() -> dict[str, Any]:
    return aspnet.extract(FIXTURES / "dotnet-mini")


def _responses(model: dict[str, Any], endpoint: str) -> list[dict[str, Any]]:
    return next(e["responses"] for e in model["endpoints"] if e["id"] == endpoint)


def test_laravel_responses_come_from_the_actions(laravel_model: dict[str, Any]) -> None:
    assert _responses(laravel_model, "EP-post-index") == [
        {"status": 200, "shape": "paginator", "per_page": 15}
    ]
    assert _responses(laravel_model, "EP-post-store") == [
        {"status": 201}, {"status": 401, "when": "anonymous"}, {"status": 422, "when": "invalid"},
    ]  # fmt: skip
    destroy = _responses(laravel_model, "EP-post-destroy")
    assert {"status": 204, "shape": "empty"} in destroy
    assert {"status": 403, "when": "denied"} in destroy  # the policy
    assert {"status": 404, "when": "not_found"} in destroy  # route model binding
    assert _responses(laravel_model, "EP-auth-show-login") == [
        {"status": 200, "shape": "html", "view": "auth.login"}  # the screen's template
    ]
    assert {"status": 302, "shape": "redirect"} in _responses(laravel_model, "EP-auth-login")


def test_aspnet_responses_come_from_handlers_and_actions(dotnet_model: dict[str, Any]) -> None:
    health = _responses(dotnet_model, "EP-get-health")
    assert health == [{"status": 200, "literal": {"status": "ok"}}]
    assert _responses(dotnet_model, "EP-get-api-products") == [{"status": 200, "shape": "list"}]
    one = _responses(dotnet_model, "EP-get-api-products-id-int")
    assert {"status": 404, "when": "not_found"} in one
    assert {"status": 404, "when": "constraint"} in one
    assert {"status": 200, "shape": "list"} in _responses(dotnet_model, "EP-orders-list")
    create = _responses(dotnet_model, "EP-orders-create")
    assert {"status": 201} in create
    assert {"status": 400, "when": "invalid"} in create  # an [ApiController] validates its body
    # A minimal API does not validate data annotations in .NET 8.
    minimal = _responses(dotnet_model, "EP-post-api-products")
    assert not any(r.get("when") == "invalid" for r in minimal)


def test_laravel_cases(laravel_model: dict[str, Any]) -> None:
    cases = golden.cases(laravel_model)
    by_id = {c["case_id"]: c for c in cases}
    assert golden.summary(cases)["by_kind"] == {
        "route": 8, "listing": 1, "missing": 1, "anonymous": 4,
    }  # fmt: skip
    # The login page becomes a React screen: no backend case for it.
    assert not any(c["endpoint_id"] == "EP-auth-show-login" for c in cases)
    # Web routes answer CSRF first in Laravel (419): no anonymous case for logout.
    assert "GC-auth-logout-anonymous" not in by_id
    store = by_id["GC-post-store-anonymous"]
    assert store["class"] == "critical"
    assert store["request"] == {
        "method": "POST", "path": "/api/posts", "headers": {"Accept": "application/json"},
        "json": {"title": "Golden case", "body": "Golden case"},
    }  # fmt: skip
    assert store["expected"] == {"status": 401, "body": {"message": "<any:string>"}}
    assert by_id["GC-post-update-anonymous"]["request"]["path"] == "/api/posts/1"
    listing = by_id["GC-post-index-listing"]["expected"]["body"]
    assert (listing["per_page"], listing["current_page"], listing["data"]) == (15, 1, "<any:array>")
    assert by_id["GC-post-show-missing"]["request"]["path"] == "/api/posts/999999"
    assert by_id["GC-post-show-missing"]["module"] == "post"
    # Requests that a wrong target would act on come last.
    kinds = [c["kind"] for c in cases]
    assert kinds[0] == "route"
    assert set(kinds[kinds.index("anonymous") :]) == {"anonymous"}
    assert golden.from_jsonl(golden.to_jsonl(cases)) == cases


def test_dotnet_cases(dotnet_model: dict[str, Any]) -> None:
    cases = golden.cases(dotnet_model)
    by_id = {c["case_id"]: c for c in cases}
    assert by_id["GC-get-health-literal"]["expected"] == {"status": 200, "body": {"status": "ok"}}
    assert by_id["GC-get-api-products-listing"]["expected"]["body"] == "<any:array>"
    bad = by_id["GC-delete-api-products-id-int-constraint"]
    assert bad["request"]["path"] == "/api/products/not-a-number"
    assert bad["expected"] == {"status": 404}
    # ASP.NET's 401 has no body to compare; clients send camelCase JSON.
    order = by_id["GC-orders-create-anonymous"]
    assert order["expected"] == {"status": 401}
    assert order["request"]["json"] == {"productId": 1}
    # The Identity API's account endpoints must exist too; ASP.NET routes ignore case.
    register = by_id["GC-identity-post-register-route"]
    assert register["expected"] == {"route": True, "ignore_case": True}
    assert register["endpoint_id"] == "AUTH-identity"


def test_parameters_of_every_form_are_filled_and_unlisted_methods_left_out() -> None:
    def endpoint(eid: str, method: str, path: str, **extra: Any) -> dict[str, Any]:
        return {"id": eid, "method": method, "path": path, "auth": {"required": True},
                "responses": [], **extra}  # fmt: skip

    model = {
        "source": {"stack": "aspnetcore@8"},
        "endpoints": [
            endpoint("EP-files", "GET", "/files/{*path}"),
            endpoint(
                "EP-item",
                "DELETE",
                "/items/{id:int?}",
                responses=[{"status": 404, "when": "constraint"}],
            ),
            endpoint("EP-options", "OPTIONS", "/items"),
        ],
    }
    by_id = {c["case_id"]: c for c in golden.cases(model)}
    assert by_id["GC-files-anonymous"]["request"]["path"] == "/files/1"
    assert by_id["GC-item-constraint"]["request"]["path"] == "/items/not-a-number"
    assert by_id["GC-item-anonymous"]["request"]["path"] == "/items/1"
    # OpenAPI lists no OPTIONS operations, so no case can check one.
    assert not any(c["endpoint_id"] == "EP-options" for c in by_id.values())


def test_matches_checks_types_keys_and_values() -> None:
    assert golden.matches({"message": "<any:string>"}, {"message": "x", "extra": 1}) == []
    assert golden.matches({"message": "<any:string>"}, {"detail": "x"}) == ["$.message: missing"]
    assert golden.matches("<any:array>", {"data": []}) == ["$: expected array, got an object"]
    assert golden.matches({"per_page": 15}, {"per_page": 10}) == ["$.per_page: expected 15, got 10"]
    assert golden.matches({"n": 1}, {"n": True}) == ["$.n: expected 1, got a boolean"]
    assert golden.matches({"n": 1}, {"n": 1.0}) == []
    assert golden.matches("<any:integer>", True) == ["$: expected integer, got a boolean"]
    assert golden.matches({"a": {"b": "<any>"}}, {"a": {"b": None}}) == []
    assert golden.matches([1, 2], [1]) == ["$: expected 2 items, got 1"]


def test_routes_match_by_segment_with_renamed_parameters() -> None:
    routes = [("GET", "/api/posts/{post_id}"), ("POST", "/api/orders")]
    assert golden.route_found("GET", "/api/posts/{post}", routes)
    assert not golden.route_found("PUT", "/api/posts/{post}", routes)
    assert not golden.route_found("GET", "/api/posts/{post}/comments", routes)
    assert not golden.route_found("POST", "/api/Orders", routes)
    assert golden.route_found("POST", "/api/Orders", routes, ignore_case=True)
    assert golden.route_found("GET", "/api/products/{id:int}", [("GET", "/api/products/{id}")])


# --- the replay, against a live target --------------------------------------------------------


def _target() -> FastAPI:
    """A migration of laravel-mini with mistakes: a page size of 10, FastAPI's own 401 body on
    update, no delete route, and comments that do not check sign-in."""
    app = FastAPI()

    def signed_in(request: Request) -> bool:
        return request.headers.get("authorization", "").startswith("Bearer ")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/login")
    def login() -> dict[str, str]:
        return {}

    @app.post("/logout")
    def logout() -> dict[str, str]:
        return {}

    @app.get("/api/posts")
    def index() -> dict[str, Any]:
        return {"current_page": 1, "data": [], "first_page_url": "/api/posts?page=1",
                "from": None, "last_page": 1, "last_page_url": "/api/posts?page=1", "links": [],
                "next_page_url": None, "path": "/api/posts", "per_page": 10,
                "prev_page_url": None, "to": None, "total": 0}  # fmt: skip

    @app.get("/api/posts/{post_id}")
    def show(post_id: int) -> JSONResponse:
        return JSONResponse({"message": f"No query results for model [Post] {post_id}"}, 404)

    @app.post("/api/posts")
    def store(request: Request) -> JSONResponse:
        if not signed_in(request):
            return JSONResponse({"message": "Unauthenticated."}, 401)
        return JSONResponse({}, 201)

    @app.put("/api/posts/{post_id}")
    def update(post_id: int, request: Request) -> JSONResponse:
        if not signed_in(request):
            return JSONResponse({"detail": "Not authenticated"}, 401)
        return JSONResponse({"id": post_id})

    @app.post("/api/posts/{post_id}/comments")
    def comment(post_id: int) -> JSONResponse:
        return JSONResponse({"post_id": post_id}, 201)

    return app


@pytest.fixture(scope="module")
def target_url() -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(_target(), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


def test_the_replay_finds_what_the_target_got_wrong(
    laravel_model: dict[str, Any], target_url: str, tmp_path: Path
) -> None:
    cases = golden.cases(laravel_model)
    (tmp_path / "cases.json").write_text(json.dumps(cases), encoding="utf-8")
    done = subprocess.run(  # the script under test, with the test's interpreter
        [sys.executable, "-c", equivalence.REPLAY_SCRIPT, target_url, "cases.json", "out.json"],
        cwd=tmp_path,
        capture_output=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    replay = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert replay["openapi"] is True
    verdicts = {v.case["case_id"]: v for v in golden.evaluate(cases, replay)}
    different = {k for k, v in verdicts.items() if v.equal is False}
    assert different == {
        "GC-post-destroy-route",  # no DELETE route
        "GC-post-destroy-anonymous",  # 405 instead of 401
        "GC-post-index-listing",  # 10 per page
        "GC-post-update-anonymous",  # {"detail": ...}
        "GC-comment-store-anonymous",  # no sign-in check: 201
    }
    assert verdicts["GC-post-index-listing"].differences == ["$.per_page: expected 15, got 10"]
    assert verdicts["GC-post-update-anonymous"].differences == ["$.message: missing"]
    assert verdicts["GC-comment-store-anonymous"].differences == [
        "status 201, expected 401",
        "$.message: missing",
    ]
    assert verdicts["GC-post-destroy-anonymous"].differences[0] == "status 405, expected 401"
    assert verdicts["GC-post-store-anonymous"].equal is True
    assert verdicts["GC-post-show-missing"].equal is True

    # The gate's view: one blocker per difference, critical first, naming the module's files.
    workdir = tmp_path / "repo"
    for name in ("app/modules/post/router.py", "app/modules/post/service.py",
                 "app/modules/comment/router.py", "app/auth/deps.py", "app/main.py"):  # fmt: skip
        (workdir / name).parent.mkdir(parents=True, exist_ok=True)
        (workdir / name).write_text("", encoding="utf-8")
    found = equivalence.blockers(list(verdicts.values()), workdir)
    assert [b["id"] for b in found][-1] == "eq-GC-post-index-listing"  # the only standard case
    comment = next(b for b in found if b["case_id"] == "GC-comment-store-anonymous")
    assert comment["file"] == "app/modules/comment/router.py"
    assert "app/auth/deps.py" in comment["excerpt"]
    assert "Answered: 201" in comment["excerpt"]
    assert "source/routes/api.php" in comment["excerpt"]
    counts = equivalence.metrics(list(verdicts.values()))
    assert (counts["cases_total"], counts["equal"], counts["different"]) == (14, 9, 5)
    assert (counts["critical_total"], counts["critical_equal"]) == (12, 8)
    assert counts["runtime_cases"] == 0

from __future__ import annotations

import pytest
from fastapi import FastAPI

from aifp.core.errors import (
    PROBLEM_MEDIA_TYPE,
    Problem,
    ProblemCode,
    ProblemError,
    code_for_status,
)
from aifp.core.settings import Settings
from aifp.main_api import create_app
from tests.helpers import make_client


@pytest.fixture
def app(unit_settings: Settings) -> FastAPI:
    app = create_app(unit_settings, readiness_checks={})

    @app.get("/_test/problem")
    async def raise_problem() -> None:
        raise ProblemError(
            Problem(
                code=ProblemCode.RUN_ALREADY_ACTIVE,
                status=409,
                title="Another run is active for this project",
                context={"active_run_no": 12},
            )
        )

    @app.get("/_test/items/{item_id}")
    async def get_item(item_id: int) -> dict[str, int]:
        return {"item_id": item_id}

    @app.get("/_test/boom")
    async def boom() -> None:
        msg = "secret internal detail sk-ant-abcdefghijklmnop"
        raise RuntimeError(msg)

    return app


def _assert_problem_shape(body: dict[str, object]) -> None:
    assert set(body) == {
        "type",
        "title",
        "status",
        "detail",
        "instance",
        "code",
        "request_id",
        "errors",
        "context",
    }
    assert body["type"] == f"urn:aifp:error:{body['code']}"


async def test_domain_problem_is_rendered(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await client.get("/_test/problem", headers={"X-Request-ID": "req_test_123"})

    assert response.status_code == 409
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = response.json()
    _assert_problem_shape(body)
    assert body["code"] == "run_already_active"
    assert body["instance"] == "/_test/problem"
    assert body["request_id"] == "req_test_123"
    assert body["context"] == {"active_run_no": 12}


async def test_unknown_route_is_not_found_problem(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await client.get("/nope")

    assert response.status_code == 404
    body = response.json()
    _assert_problem_shape(body)
    assert body["code"] == "not_found"
    assert body["detail"] is None


async def test_wrong_method_keeps_allow_header(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await client.post("/healthz")

    assert response.status_code == 405
    assert response.json()["code"] == "method_not_allowed"
    assert "GET" in response.headers["allow"]


async def test_validation_errors_are_listed(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await client.get("/_test/items/not-a-number")

    assert response.status_code == 422
    body = response.json()
    _assert_problem_shape(body)
    assert body["code"] == "validation_failed"
    assert body["errors"][0]["loc"] == ["path", "item_id"]
    assert body["errors"][0]["type"] == "int_parsing"


async def test_unhandled_exception_never_leaks_message(app: FastAPI) -> None:
    async with make_client(app) as client:
        response = await client.get("/_test/boom")

    assert response.status_code == 500
    body = response.json()
    _assert_problem_shape(body)
    assert body["code"] == "internal_error"
    assert body["detail"] is None
    assert "secret internal detail" not in response.text
    assert body["request_id"]


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (400, ProblemCode.VALIDATION_FAILED),
        (404, ProblemCode.NOT_FOUND),
        (418, ProblemCode.VALIDATION_FAILED),
        (429, ProblemCode.RATE_LIMITED),
        (501, ProblemCode.NOT_IMPLEMENTED),
        (502, ProblemCode.INTERNAL_ERROR),
        (503, ProblemCode.SERVICE_UNAVAILABLE),
    ],
)
def test_code_for_status(status: int, code: ProblemCode) -> None:
    assert code_for_status(status) is code


def test_problem_defaults_title_and_nulls() -> None:
    body = Problem(code=ProblemCode.GONE, status=410).to_dict()
    assert body["title"] == "gone"
    assert body["errors"] is None
    assert body["context"] is None

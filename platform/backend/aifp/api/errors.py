"""Map exceptions to RFC 9457 ``application/problem+json`` responses (13 §1.5)."""

from __future__ import annotations

from dataclasses import replace
from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from aifp.api.middleware import REQUEST_ID_HEADER
from aifp.core.errors import (
    PROBLEM_MEDIA_TYPE,
    FieldError,
    Problem,
    ProblemCode,
    ProblemError,
    code_for_status,
)
from aifp.core.logging import get_logger

log = get_logger(__name__)


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


def problem_response(
    problem: Problem, request: Request, headers: dict[str, str] | None = None
) -> JSONResponse:
    problem = replace(
        problem,
        instance=problem.instance or request.url.path,
        request_id=problem.request_id or _request_id(request),
    )
    response_headers = {**(problem.headers or {}), **(headers or {})}
    if problem.request_id:
        response_headers[REQUEST_ID_HEADER] = problem.request_id
    return JSONResponse(
        problem.to_dict(),
        status_code=problem.status,
        media_type=PROBLEM_MEDIA_TYPE,
        headers=response_headers,
    )


async def _handle_problem(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, ProblemError)
    return problem_response(exc.problem, request)


async def _handle_http(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    default_phrase = HTTPStatus(exc.status_code).phrase
    detail = exc.detail if isinstance(exc.detail, str) and exc.detail != default_phrase else None
    problem = Problem(code=code_for_status(exc.status_code), status=exc.status_code, detail=detail)
    return problem_response(problem, request, headers=dict(exc.headers or {}))


async def _handle_validation(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = tuple(
        FieldError(
            loc=tuple(err.get("loc", ())),
            msg=str(err.get("msg", "")),
            type=str(err.get("type", "")),
        )
        for err in exc.errors()
    )
    problem = Problem(code=ProblemCode.VALIDATION_FAILED, status=422, errors=errors)
    return problem_response(problem, request)


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    log.error("http.unhandled_exception", error_type=type(exc).__name__, exc_info=exc)
    # Never echo exception text: it may contain internals or secrets.
    problem = Problem(code=ProblemCode.INTERNAL_ERROR, status=500)
    return problem_response(problem, request)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ProblemError, _handle_problem)
    app.add_exception_handler(StarletteHTTPException, _handle_http)
    app.add_exception_handler(RequestValidationError, _handle_validation)
    app.add_exception_handler(Exception, _handle_unexpected)

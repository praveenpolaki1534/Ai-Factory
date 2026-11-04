"""RFC 9457 problem details (13 §1.5). Framework-agnostic; HTTP wiring lives in ``aifp.api``.

``type`` is always ``urn:aifp:error:<code>``; ``code`` is the stable machine identifier.
Absent optional members are ``null``, never omitted (13 §1.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_PREFIX = "urn:aifp:error:"


class ProblemCode(StrEnum):
    """Catalogue from 13 §1.5. Add new codes there first."""

    UNAUTHENTICATED = "unauthenticated"
    CSRF_FAILED = "csrf_failed"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    VALIDATION_FAILED = "validation_failed"
    CONFLICT = "conflict"
    INVALID_STATE_TRANSITION = "invalid_state_transition"
    RUN_ALREADY_ACTIVE = "run_already_active"
    SANDBOX_BUSY = "sandbox_busy"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    PRECONDITION_FAILED = "precondition_failed"
    PAYLOAD_TOO_LARGE = "payload_too_large"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    UPLOAD_REJECTED = "upload_rejected"
    DUPLICATE_DOCUMENT = "duplicate_document"
    GIT_URL_REJECTED = "git_url_rejected"
    GIT_CLONE_FAILED = "git_clone_failed"
    BUDGET_EXHAUSTED = "budget_exhausted"
    APPROVAL_REQUIRED = "approval_required"
    PRICING_UNVERIFIED = "pricing_unverified"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_CREDENTIALS_INVALID = "provider_credentials_invalid"
    PREVIEW_NOT_RUNNING = "preview_not_running"
    EXPORT_NOT_READY = "export_not_ready"
    EXPORT_BLOCKED_SECRETS = "export_blocked_secrets"
    GONE = "gone"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXCEEDED = "quota_exceeded"
    INTERNAL_ERROR = "internal_error"
    NOT_IMPLEMENTED = "not_implemented"
    SERVICE_UNAVAILABLE = "service_unavailable"


DEFAULT_TITLES: dict[ProblemCode, str] = {
    ProblemCode.UNAUTHENTICATED: "Authentication required",
    ProblemCode.CSRF_FAILED: "CSRF token missing or invalid",
    ProblemCode.FORBIDDEN: "Insufficient permissions",
    ProblemCode.NOT_FOUND: "Resource not found",
    ProblemCode.METHOD_NOT_ALLOWED: "Method not allowed",
    ProblemCode.VALIDATION_FAILED: "Request validation failed",
    ProblemCode.CONFLICT: "Conflict",
    ProblemCode.INTERNAL_ERROR: "Internal server error",
    ProblemCode.SERVICE_UNAVAILABLE: "Service unavailable",
    ProblemCode.RATE_LIMITED: "Too many requests",
    ProblemCode.PAYLOAD_TOO_LARGE: "Payload too large",
    ProblemCode.UNSUPPORTED_MEDIA_TYPE: "Unsupported media type",
}

STATUS_TO_CODE: dict[int, ProblemCode] = {
    400: ProblemCode.VALIDATION_FAILED,
    401: ProblemCode.UNAUTHENTICATED,
    403: ProblemCode.FORBIDDEN,
    404: ProblemCode.NOT_FOUND,
    405: ProblemCode.METHOD_NOT_ALLOWED,
    409: ProblemCode.CONFLICT,
    410: ProblemCode.GONE,
    412: ProblemCode.PRECONDITION_FAILED,
    413: ProblemCode.PAYLOAD_TOO_LARGE,
    415: ProblemCode.UNSUPPORTED_MEDIA_TYPE,
    422: ProblemCode.VALIDATION_FAILED,
    429: ProblemCode.RATE_LIMITED,
    500: ProblemCode.INTERNAL_ERROR,
    501: ProblemCode.NOT_IMPLEMENTED,
    503: ProblemCode.SERVICE_UNAVAILABLE,
}


@dataclass(frozen=True, slots=True)
class FieldError:
    loc: tuple[str | int, ...]
    msg: str
    type: str

    def to_dict(self) -> dict[str, Any]:
        return {"loc": list(self.loc), "msg": self.msg, "type": self.type}


@dataclass(frozen=True, slots=True)
class Problem:
    code: ProblemCode
    status: int
    title: str | None = None
    detail: str | None = None
    instance: str | None = None
    request_id: str | None = None
    errors: tuple[FieldError, ...] | None = None
    context: dict[str, Any] | None = field(default=None)
    # Response headers (e.g. Retry-After); not part of the body.
    headers: dict[str, str] | None = field(default=None, compare=False)

    @property
    def type(self) -> str:
        return f"{PROBLEM_TYPE_PREFIX}{self.code.value}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "title": self.title or DEFAULT_TITLES.get(self.code, self.code.value.replace("_", " ")),
            "status": self.status,
            "detail": self.detail,
            "instance": self.instance,
            "code": self.code.value,
            "request_id": self.request_id,
            "errors": [e.to_dict() for e in self.errors] if self.errors is not None else None,
            "context": self.context,
        }


class ProblemError(Exception):
    """Raise from domain code to return a specific problem response."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(problem.detail or problem.code.value)
        self.problem = problem


def problem(
    code: ProblemCode,
    status: int,
    detail: str | None = None,
    *,
    errors: tuple[FieldError, ...] | None = None,
    context: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> ProblemError:
    """Shorthand: ``raise problem(ProblemCode.NOT_FOUND, 404)``."""
    return ProblemError(
        Problem(
            code=code, status=status, detail=detail, errors=errors, context=context, headers=headers
        )
    )


def not_found() -> ProblemError:
    # Unknown and inaccessible resources look identical (13 §1.3, 09 SC-08).
    return problem(ProblemCode.NOT_FOUND, 404)


def forbidden(detail: str | None = None) -> ProblemError:
    return problem(ProblemCode.FORBIDDEN, 403, detail)


def conflict(detail: str, code: ProblemCode = ProblemCode.CONFLICT) -> ProblemError:
    return problem(code, 409, detail)


def field_error(field_name: str, message: str, error_type: str = "value_error") -> ProblemError:
    return problem(
        ProblemCode.VALIDATION_FAILED,
        422,
        errors=(FieldError(loc=("body", field_name), msg=message, type=error_type),),
    )


_SERVER_ERROR_MIN = 500


def code_for_status(status: int) -> ProblemCode:
    """Map an HTTP status without a domain-specific code to the closest catalogue entry."""
    if status in STATUS_TO_CODE:
        return STATUS_TO_CODE[status]
    if status >= _SERVER_ERROR_MIN:
        return ProblemCode.INTERNAL_ERROR
    return ProblemCode.VALIDATION_FAILED

"""Credential connection probe (10 E1.7): the real Anthropic SDK against a mock transport."""

from __future__ import annotations

from collections.abc import Callable

import httpx2
import pytest

from aifp.llm.models import ConnectionStatus, CredentialStatus, connection_status
from aifp.llm.probe import ProviderProbe

KEY = "sk-ant-api03-EXAMPLE-probe-key-0123456789abcdef"
MODELS = {
    "data": [
        {
            "type": "model",
            "id": "claude-haiku-5-5",
            "display_name": "Claude Haiku 5.5",
            "created_at": "2026-01-01T00:00:00Z",
        }
    ],
    "has_more": False,
    "first_id": "claude-haiku-5-5",
    "last_id": "claude-haiku-5-5",
}

Handler = Callable[[httpx2.Request], httpx2.Response]


def probe_with(handler: Handler, requests: list[httpx2.Request] | None = None) -> ProviderProbe:
    def record(request: httpx2.Request) -> httpx2.Response:
        if requests is not None:
            requests.append(request)
        return handler(request)

    return ProviderProbe(
        timeout_s=5,
        http_client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(record)),
    )


def error(status: int, kind: str) -> Handler:
    body = {"type": "error", "error": {"type": kind, "message": f"provider says {KEY}"}}
    return lambda _request: httpx2.Response(status, json=body)


async def test_a_valid_key_lists_one_model() -> None:
    seen: list[httpx2.Request] = []
    outcome = await probe_with(lambda _r: httpx2.Response(200, json=MODELS), seen)(
        kind="anthropic", api_key=KEY, base_url=None
    )
    assert outcome.result == "valid"
    assert outcome.error() is None
    assert outcome.latency_ms is not None
    assert outcome.latency_ms >= 0
    [request] = seen  # exactly one call: SDK retries are off
    assert request.method == "GET"
    assert str(request.url) == "https://api.anthropic.com/v1/models?limit=1"
    assert request.headers["authorization"] == f"Bearer {KEY}"


async def test_custom_base_url_is_used() -> None:
    seen: list[httpx2.Request] = []
    await probe_with(lambda _r: httpx2.Response(200, json=MODELS), seen)(
        kind="anthropic", api_key=KEY, base_url="https://llm-proxy.example.com"
    )
    assert str(seen[0].url).startswith("https://llm-proxy.example.com/v1/models")


@pytest.mark.parametrize(
    ("status", "kind", "result", "code"),
    [
        (401, "authentication_error", "invalid", "invalid_key"),
        (403, "permission_error", "invalid", "permission_denied"),
        (429, "rate_limit_error", "unreachable", "rate_limited"),
        (500, "api_error", "unreachable", "provider_error"),
        (529, "overloaded_error", "unreachable", "provider_error"),
        (404, "not_found_error", "unreachable", "unexpected_response"),
    ],
)
async def test_status_classification(status: int, kind: str, result: str, code: str) -> None:
    seen: list[httpx2.Request] = []
    outcome = await probe_with(error(status, kind), seen)(
        kind="anthropic", api_key=KEY, base_url=None
    )
    assert (outcome.result, outcome.code, outcome.http_status) == (result, code, status)
    assert len(seen) == 1
    stored = outcome.error()
    assert stored is not None
    assert stored["outcome"] == result
    # Provider text is never copied: it could echo the key or other request data.
    assert KEY not in str(stored)
    assert "provider says" not in str(stored)


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (httpx2.ConnectError("connection refused"), "connection_failed"),
        (httpx2.ReadTimeout("timed out"), "timeout"),
    ],
)
async def test_transport_failures_are_unreachable(exc: Exception, code: str) -> None:
    def fail(_request: httpx2.Request) -> httpx2.Response:
        raise exc

    outcome = await probe_with(fail)(kind="anthropic", api_key=KEY, base_url=None)
    assert (outcome.result, outcome.code) == ("unreachable", code)


async def test_a_200_that_is_not_a_model_list_is_unexpected() -> None:
    outcome = await probe_with(lambda _r: httpx2.Response(200, text="<html>login</html>"))(
        kind="anthropic", api_key=KEY, base_url=None
    )
    assert (outcome.result, outcome.code) == ("unreachable", "unexpected_response")


async def test_other_kinds_have_no_probe_yet() -> None:
    with pytest.raises(NotImplementedError):
        await ProviderProbe()(kind="openai", api_key=KEY, base_url=None)


@pytest.mark.parametrize(
    ("status", "error", "expected"),
    [
        (None, None, ConnectionStatus.NOT_CONFIGURED),
        (CredentialStatus.UNTESTED, None, ConnectionStatus.UNTESTED),
        (CredentialStatus.VALID, None, ConnectionStatus.CONNECTED),
        (CredentialStatus.INVALID, {"outcome": "invalid"}, ConnectionStatus.INVALID_KEY),
        (CredentialStatus.VALID, {"outcome": "unreachable"}, ConnectionStatus.UNREACHABLE),
        (CredentialStatus.UNTESTED, {"outcome": "unreachable"}, ConnectionStatus.UNREACHABLE),
    ],
)
def test_connection_status(
    status: CredentialStatus | None, error: dict[str, str] | None, expected: ConnectionStatus
) -> None:
    assert connection_status(status, error) is expected

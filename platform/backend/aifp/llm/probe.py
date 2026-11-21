"""Credential connection tests (10 E1.7, 13 §2.22, 09 SC-15).

A probe makes one minimal, non-generative provider call and classifies the result:

- ``valid``: the provider accepted the key.
- ``invalid``: the provider rejected the key (401/403). The credential is marked ``invalid``.
- ``unreachable``: no verdict on the key (network error, timeout, 429, 5xx, unexpected answer, or a
  base URL that fails SC-29 at call time). The credential keeps its status.

Anthropic uses the Models API (``GET /v1/models?limit=1``) through the official SDK (06 §4.1) with
SDK retries off. A custom base URL is reached only at the addresses its check returned (``checked``,
09 SC-29). Provider error text is never copied into results: messages are fixed strings,
so nothing a provider echoes can reach logs, audit rows or the API.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal, Protocol

import anthropic

from aifp.core.logging import get_logger
from aifp.core.netguard import CheckedUrl
from aifp.llm.adapters.anthropic import pinned_client_factory
from aifp.llm.models import ProviderKind

log = get_logger(__name__)

if TYPE_CHECKING:
    import httpx2

    HttpClientFactory = Callable[[], httpx2.AsyncClient]

PROBE_TIMEOUT_S = 15.0
_FORBIDDEN = 403
_SERVER_ERROR = 500
_UNEXPECTED = "The endpoint answered unexpectedly; check the base URL"

ProbeResult = Literal["valid", "invalid", "unreachable"]


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    result: ProbeResult
    code: str | None = None
    message: str | None = None
    http_status: int | None = None
    latency_ms: int | None = None

    def error(self) -> dict[str, object] | None:
        """``provider_credentials.last_error`` for this outcome (None when valid)."""
        if self.result == "valid":
            return None
        return {
            "outcome": self.result,
            "code": self.code,
            "message": self.message,
            "http_status": self.http_status,
        }


class Probe(Protocol):
    async def __call__(
        self, *, kind: str, api_key: str, base_url: str | None, checked: CheckedUrl | None = None
    ) -> ProbeOutcome: ...


@dataclass
class ProviderProbe:
    """The production probe. ``http_client_factory`` exists for tests (mock transports)."""

    timeout_s: float = PROBE_TIMEOUT_S
    http_client_factory: HttpClientFactory | None = field(default=None)

    async def __call__(
        self, *, kind: str, api_key: str, base_url: str | None, checked: CheckedUrl | None = None
    ) -> ProbeOutcome:
        if kind == ProviderKind.ANTHROPIC:
            return await self._anthropic(api_key=api_key, base_url=base_url, checked=checked)
        msg = f"no connection test for provider kind {kind!r} yet"
        raise NotImplementedError(msg)

    async def _anthropic(
        self, *, api_key: str, base_url: str | None, checked: CheckedUrl | None
    ) -> ProbeOutcome:
        factory = self.http_client_factory
        if factory is None and checked is not None:
            factory = pinned_client_factory(checked)
        http_client = factory() if factory else None
        client = anthropic.AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
            max_retries=0,  # one attempt: a test reports what happened, retries are the user's
            timeout=self.timeout_s,
            http_client=http_client,
        )
        started = time.perf_counter()
        try:
            await client.models.list(limit=1)
            outcome = ProbeOutcome("valid", http_status=200)
        except anthropic.AuthenticationError:
            outcome = ProbeOutcome(
                "invalid", "invalid_key", "The provider rejected the API key", 401
            )
        except anthropic.PermissionDeniedError:
            outcome = ProbeOutcome(
                "invalid",
                "permission_denied",
                "The API key is not allowed to list models",
                _FORBIDDEN,
            )
        except anthropic.RateLimitError:
            outcome = ProbeOutcome(
                "unreachable", "rate_limited", "The provider is rate limiting this key", 429
            )
        except anthropic.APITimeoutError:
            outcome = ProbeOutcome(
                "unreachable", "timeout", f"No answer within {self.timeout_s:.0f} seconds"
            )
        except anthropic.APIConnectionError:
            outcome = ProbeOutcome(
                "unreachable", "connection_failed", "Could not connect to the provider"
            )
        except anthropic.APIStatusError as exc:
            status = exc.status_code
            if status >= _SERVER_ERROR:
                outcome = ProbeOutcome(
                    "unreachable", "provider_error", "The provider reported an error", status
                )
            else:
                outcome = ProbeOutcome("unreachable", "unexpected_response", _UNEXPECTED, status)
        except anthropic.APIError:
            outcome = ProbeOutcome("unreachable", "unexpected_response", _UNEXPECTED)
        except Exception as exc:
            # A custom base URL can answer anything (e.g. an HTML page with 200), and the SDK may
            # then fail while parsing. Log the type only: messages can carry response content.
            log.warning("credential_probe.unparseable_response", error_type=type(exc).__name__)
            outcome = ProbeOutcome("unreachable", "unexpected_response", _UNEXPECTED)
        finally:
            await client.close()
        latency = round((time.perf_counter() - started) * 1000)
        return ProbeOutcome(
            outcome.result, outcome.code, outcome.message, outcome.http_status, latency
        )

"""JSON calls to an outside provider's API: a project-management tool (17 §6, from the worker)
or a Git host listing a repository's branches (17 §4, from the api).

Every call goes through the platform's outbound rules (:mod:`aifp.core.netguard`: https, a DNS
name, no private, loopback or reserved address) and connects only to the addresses that check
returned (:mod:`aifp.core.pinned_http`), so a provider URL cannot be turned against the
platform's own network. Redirects are not followed; answers are capped in size; the credential
travels only in a header, never in a URL.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlencode

import httpx

from aifp.core.netguard import CheckedUrl, Resolver, UrlRejectedError, check_endpoint
from aifp.core.netguard import system_resolver as _system_resolver
from aifp.core.pinned_http import pinned_transport

USER_AGENT = "aifp-integrations/1"
TIMEOUT_S = 20.0
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class ProviderError(Exception):
    """A provider call that failed. ``message`` is safe to show and store (no credential, no
    response body); ``retryable`` says whether trying again later may help."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.retryable = retryable


def _refusal(status: int) -> ProviderError:
    if status in {401, 403}:
        return ProviderError(
            f"the provider refused the credential ({status}): check the token and its access",
            status=status,
        )
    if status == 404:
        return ProviderError("the provider found nothing there (404)", status=status)
    if status == 429 or status >= 500:
        return ProviderError(
            f"the provider is unavailable or limiting requests ({status})",
            status=status,
            retryable=True,
        )
    return ProviderError(f"the provider answered {status}", status=status)


class Http:
    """One provider's base URL and headers; ``transport`` replaces the network in tests."""

    def __init__(
        self,
        base_url: str,
        headers: dict[str, str],
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver = _system_resolver,
        allow_private: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        # A self-hosted tool on the platform's own network (E11): an operator's opt-in.
        self.allow_private = allow_private
        self.headers = {"User-Agent": USER_AGENT, "Accept": "application/json", **headers}
        self.transport = transport
        self.resolver = resolver
        self._checked: CheckedUrl | None = None

    async def _check(self) -> CheckedUrl:
        if self._checked is None:
            try:
                self._checked = await check_endpoint(
                    self.base_url, allow_private=self.allow_private, resolver=self.resolver
                )
            except UrlRejectedError as exc:
                raise ProviderError(f"the provider URL is not allowed: {exc.message}") from None
        return self._checked

    async def call(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        form_body: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        content_type: str = "application/json",
    ) -> Any:
        """The JSON answer of ``method path`` (relative to the base URL); None for no content."""
        transport = self.transport
        if transport is None:
            transport = pinned_transport(await self._check())
        headers = dict(self.headers)
        body: bytes | None = None
        if json_body is not None:
            headers["Content-Type"] = content_type
            body = json.dumps(json_body).encode()
        elif form_body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(form_body).encode()
        url = f"{self.base_url}/{path.lstrip('/')}" if path else self.base_url
        try:
            async with (
                httpx.AsyncClient(
                    timeout=TIMEOUT_S, follow_redirects=False, transport=transport
                ) as client,
                client.stream(method, url, headers=headers, content=body, params=params) as answer,
            ):
                raw = bytearray()
                async for chunk in answer.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise ProviderError("the provider's answer is too large")
                status = answer.status_code
        except httpx.TimeoutException:
            raise ProviderError("the provider did not answer in time", retryable=True) from None
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"the provider could not be reached ({type(exc).__name__})", retryable=True
            ) from None
        if not 200 <= status < 300:
            raise _refusal(status)
        if not raw.strip():
            return None
        try:
            return json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ProviderError("the provider's answer is not JSON") from None

    async def graphql(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """A GraphQL query's ``data``; errors without data fail the call."""
        answer = await self.call("POST", "", json_body={"query": query, "variables": variables})
        if not isinstance(answer, dict):
            raise ProviderError("the provider's answer is not a GraphQL response")
        data = answer.get("data")
        errors = answer.get("errors") or []
        if not isinstance(data, dict) or (errors and not any(v for v in data.values())):
            first = errors[0] if errors and isinstance(errors[0], dict) else {}
            kind = str((first.get("extensions") or {}).get("code") or first.get("type") or "")
            denied = kind.upper() in {"FORBIDDEN", "AUTHENTICATION_ERROR", "UNAUTHENTICATED"}
            raise ProviderError(
                "the provider refused the credential: check the token and its access"
                if denied
                else "the provider could not answer the query",
                status=401 if denied else None,
            )
        return data

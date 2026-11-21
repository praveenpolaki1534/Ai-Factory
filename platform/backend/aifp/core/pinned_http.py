"""Connect-time pinning for calls to checked endpoints (09 SC-29; P10 slice 7).

:func:`aifp.core.netguard.check_endpoint` resolves a host and checks every address. An HTTP
library would then resolve the host again when it connects, so a DNS server that answers a public
address to the check and a private one to the connection (DNS rebinding) could still reach the
platform's own network. The transports here close that gap: the connection goes only to the
addresses the check returned.

- The request keeps its URL, so the ``Host`` header, TLS SNI and certificate verification still
  use the host name, not the address.
- A connection to any other host (a redirect elsewhere, say) is refused; the addresses are tried
  in order, and one in a blocked range is refused again unless private destinations are allowed.
- No proxy from the environment is used (a proxy would resolve the host itself).

:func:`pinned_transport` is for ``httpx`` (plugin HTTP tools); :func:`pinned_transport_v2` for
``httpx2``, which the MCP SDK (:mod:`aifp.agents.mcp_client`) and the Anthropic SDK (custom model
provider base URLs, :mod:`aifp.llm.providers`, :mod:`aifp.llm.probe`) use.

``allow_private`` defaults to what the check allowed (``CheckedUrl.private_allowed``).
"""

from __future__ import annotations

import ssl
from collections.abc import Iterable
from typing import Any

import httpcore
import httpcore2
import httpx
import httpx2

from aifp.core.netguard import CheckedUrl, is_blocked_address


def _targets(checked: CheckedUrl, host: str, *, allow_private: bool) -> tuple[str, ...] | str:
    """The addresses a connection to ``host`` may use, or why it is refused."""
    if host.strip("[]").lower() != checked.host.strip("[]").lower():
        return f"a connection to {host} is not to the checked host {checked.host}"
    allowed = tuple(a for a in checked.addresses if allow_private or not is_blocked_address(a))
    if not allowed:
        return f"no permitted address for {checked.host}"
    return allowed


class _PinnedBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, checked: CheckedUrl, *, allow_private: bool) -> None:
        self.checked = checked
        self.allow_private = allow_private
        self.inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's interface
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        targets = _targets(self.checked, host, allow_private=self.allow_private)
        if isinstance(targets, str):
            raise httpcore.ConnectError(targets)
        failure: Exception | None = None
        for address in targets:
            try:
                return await self.inner.connect_tcp(
                    address, port, timeout=timeout, local_address=local_address,
                    socket_options=socket_options,
                )  # fmt: skip
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                failure = exc
        assert failure is not None
        raise failure

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's interface
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        msg = "unix sockets are not checked endpoints"
        raise httpcore.ConnectError(msg)

    async def sleep(self, seconds: float) -> None:
        await self.inner.sleep(seconds)


class _PinnedBackendV2(httpcore2.AsyncNetworkBackend):
    def __init__(self, checked: CheckedUrl, *, allow_private: bool) -> None:
        self.checked = checked
        self.allow_private = allow_private
        self.inner = httpcore2.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's interface
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        targets = _targets(self.checked, host, allow_private=self.allow_private)
        if isinstance(targets, str):
            raise httpcore2.ConnectError(targets)
        failure: Exception | None = None
        for address in targets:
            try:
                return await self.inner.connect_tcp(
                    address, port, timeout=timeout, local_address=local_address,
                    socket_options=socket_options,
                )  # fmt: skip
            except (httpcore2.ConnectError, httpcore2.ConnectTimeout) as exc:
                failure = exc
        assert failure is not None
        raise failure

    async def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,  # noqa: ASYNC109 - httpcore's interface
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore2.AsyncNetworkStream:
        msg = "unix sockets are not checked endpoints"
        raise httpcore2.ConnectError(msg)

    async def sleep(self, seconds: float) -> None:
        await self.inner.sleep(seconds)


MAX_CONNECTIONS = 100  # httpx's own defaults
MAX_KEEPALIVE = 20
KEEPALIVE_EXPIRY_S = 5.0


def pinned_transport(
    checked: CheckedUrl,
    *,
    allow_private: bool | None = None,
    ssl_context: ssl.SSLContext | None = None,
    max_connections: int = MAX_CONNECTIONS,
    max_keepalive: int = MAX_KEEPALIVE,
) -> httpx.AsyncHTTPTransport:
    """An ``httpx`` transport that connects only to ``checked``'s addresses."""
    private = checked.private_allowed if allow_private is None else allow_private
    context = ssl_context or httpx.create_ssl_context(trust_env=False)
    transport = httpx.AsyncHTTPTransport(verify=context, trust_env=False)
    transport._pool = httpcore.AsyncConnectionPool(  # its network backend is the point
        ssl_context=context,
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive,
        keepalive_expiry=KEEPALIVE_EXPIRY_S,
        network_backend=_PinnedBackend(checked, allow_private=private),
    )
    return transport


def pinned_transport_v2(
    checked: CheckedUrl,
    *,
    allow_private: bool | None = None,
    ssl_context: ssl.SSLContext | None = None,
    max_connections: int = MAX_CONNECTIONS,
    max_keepalive: int = MAX_KEEPALIVE,
) -> httpx2.AsyncHTTPTransport:
    """The same for ``httpx2`` (the MCP and Anthropic SDKs' client)."""
    private = checked.private_allowed if allow_private is None else allow_private
    context = ssl_context or httpx2.create_ssl_context(trust_env=False)
    transport = httpx2.AsyncHTTPTransport(verify=context, trust_env=False)
    transport._pool = httpcore2.AsyncConnectionPool(  # its network backend is the point
        ssl_context=context,
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive,
        keepalive_expiry=KEEPALIVE_EXPIRY_S,
        network_backend=_PinnedBackendV2(checked, allow_private=private),
    )
    return transport

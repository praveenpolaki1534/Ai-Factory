"""Outbound URL validation for control-plane network calls (09 SC-29, SC-42).

Rules (SC-29, adapted for provider endpoints by SC-42):

1. Strict parse. Scheme ``https``; ``http`` only for an endpoint explicitly allowed to be private
   (self-hosted Ollama/vLLM). No embedded credentials, query or fragment.
2. The host is a DNS name. IP literals are allowed only for private-allowed endpoints.
3. Every resolved A/AAAA address must be outside the blocked ranges below, unless private
   destinations are allowed for this endpoint.

Validation happens when a URL is saved and again right before each call. A call made by an HTTP
library resolves the name once more, so a rebinding DNS server could still answer differently in
between. Plugin calls and custom model provider base URLs connect only to the checked addresses
(:mod:`aifp.core.pinned_http`); sandboxes go through the egress proxy (SC-32).
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit, urlunsplit

MAX_URL_LENGTH = 2048

BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = tuple(
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "::ffff:0:0/96",
    )
)

Resolver = Callable[[str, int], Awaitable[list[str]]]


class UrlRejectedError(ValueError):
    """The URL fails a rule. ``reason`` is a stable code; ``message`` is safe to show users."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass(frozen=True, slots=True)
class CheckedUrl:
    url: str  # normalised: lower-case scheme/host, no trailing slash
    host: str
    port: int
    addresses: tuple[str, ...]
    private_allowed: bool = False  # the check let private destinations through


def is_blocked_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # drop an IPv6 zone id
    return any(ip in net for net in BLOCKED_NETWORKS if ip.version == net.version)


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def parse_endpoint(url: str, *, allow_private: bool) -> tuple[SplitResult, str, int]:
    """Syntax rules 1-2. Returns the split URL, host and port."""
    if len(url) > MAX_URL_LENGTH:
        raise UrlRejectedError("too_long", f"The URL is longer than {MAX_URL_LENGTH} characters")
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        raise UrlRejectedError("malformed", "The URL contains whitespace or control characters")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise UrlRejectedError("malformed", "The URL could not be parsed") from exc
    scheme = parts.scheme.lower()
    allowed = {"https", "http"} if allow_private else {"https"}
    if scheme not in allowed:
        raise UrlRejectedError("scheme", "Only https:// URLs are allowed")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise UrlRejectedError("credentials_in_url", "Credentials must not be part of the URL")
    if parts.query or parts.fragment:
        raise UrlRejectedError("query_or_fragment", "The URL must not have a query or fragment")
    host = (parts.hostname or "").lower()
    if not host:
        raise UrlRejectedError("malformed", "The URL has no host")
    if _is_ip_literal(host) and not allow_private:
        raise UrlRejectedError("ip_literal", "Use a DNS name; IP addresses are not allowed")
    return parts, host, port or (443 if scheme == "https" else 80)


async def check_endpoint(
    url: str, *, allow_private: bool, resolver: Resolver = system_resolver
) -> CheckedUrl:
    """Apply all rules. Raises :class:`UrlRejectedError`; returns the URL and its addresses."""
    parts, host, port = parse_endpoint(url, allow_private=allow_private)
    if _is_ip_literal(host):
        addresses = [host]
    else:
        try:
            addresses = await resolver(host, port)
        except (OSError, UnicodeError) as exc:
            raise UrlRejectedError(
                "unresolvable", f"The host {host} could not be resolved"
            ) from exc
        if not addresses:
            raise UrlRejectedError("unresolvable", f"The host {host} could not be resolved")
    if not allow_private and any(is_blocked_address(a) for a in addresses):
        raise UrlRejectedError(
            "private_address",
            f"The host {host} resolves to a private, loopback, link-local or reserved address",
        )
    netloc = parts.netloc.lower()
    normalised = urlunsplit((parts.scheme.lower(), netloc, parts.path.rstrip("/"), "", ""))
    return CheckedUrl(
        url=normalised,
        host=host,
        port=port,
        addresses=tuple(addresses),
        private_allowed=allow_private,
    )

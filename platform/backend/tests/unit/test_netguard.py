"""Outbound URL rules for provider endpoints (09 SC-29, SC-42). DNS is faked: no network."""

from __future__ import annotations

import pytest

from aifp.core.netguard import Resolver, UrlRejectedError, check_endpoint, is_blocked_address

PUBLIC = "93.184.215.14"


def resolver(*addresses: str) -> Resolver:
    async def resolve(_host: str, _port: int) -> list[str]:
        return list(addresses)

    return resolve


async def failing_resolver(_host: str, _port: int) -> list[str]:
    raise OSError("Name or service not known")


async def test_public_https_endpoint_is_normalised() -> None:
    checked = await check_endpoint(
        "HTTPS://Api.Example.com:8443/v1/", allow_private=False, resolver=resolver(PUBLIC)
    )
    assert checked.url == "https://api.example.com:8443/v1"
    assert checked.host == "api.example.com"
    assert checked.port == 8443
    assert checked.addresses == (PUBLIC,)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://api.example.com", "scheme"),
        ("ftp://api.example.com", "scheme"),
        ("file:///etc/passwd", "scheme"),
        ("https://user:pass@api.example.com", "credentials_in_url"),
        ("https://token@api.example.com", "credentials_in_url"),
        ("https://api.example.com/v1?x=1", "query_or_fragment"),
        ("https://api.example.com/#frag", "query_or_fragment"),
        ("https://169.254.169.254/latest/meta-data", "ip_literal"),
        ("https://[::1]/", "ip_literal"),
        ("https:///nohost", "malformed"),
        ("https://api.example.com:99999", "malformed"),
        ("https://api.exa mple.com", "malformed"),
        ("https://api.example.com/" + "a" * 2100, "too_long"),
    ],
)
async def test_syntax_rules(url: str, reason: str) -> None:
    with pytest.raises(UrlRejectedError) as caught:
        await check_endpoint(url, allow_private=False, resolver=resolver(PUBLIC))
    assert caught.value.reason == reason


@pytest.mark.parametrize(
    "address",
    [
        "0.1.2.3",
        "10.0.0.5",
        "100.64.0.1",
        "127.0.0.1",
        "169.254.169.254",
        "172.16.5.4",
        "192.0.0.8",
        "192.168.1.1",
        "198.18.0.1",
        "224.0.0.1",
        "240.0.0.1",
        "::",
        "::1",
        "fd00::1",
        "fe80::1%eth0",
        "::ffff:10.0.0.1",
    ],
)
async def test_any_blocked_address_rejects_the_host(address: str) -> None:
    assert is_blocked_address(address)
    with pytest.raises(UrlRejectedError) as caught:
        await check_endpoint(
            "https://rebind.example.com", allow_private=False, resolver=resolver(PUBLIC, address)
        )
    assert caught.value.reason == "private_address"


@pytest.mark.parametrize("address", ["8.8.8.8", PUBLIC, "2606:4700:4700::1111"])
def test_public_addresses_pass(address: str) -> None:
    assert not is_blocked_address(address)


async def test_unresolvable_hosts_are_rejected() -> None:
    with pytest.raises(UrlRejectedError) as caught:
        await check_endpoint(
            "https://nowhere.invalid", allow_private=False, resolver=failing_resolver
        )
    assert caught.value.reason == "unresolvable"
    with pytest.raises(UrlRejectedError):
        await check_endpoint("https://empty.example.com", allow_private=False, resolver=resolver())


async def test_private_endpoints_need_the_explicit_allowance() -> None:
    # Self-hosted Ollama: http and private addresses only for allow_private endpoints (SC-42).
    checked = await check_endpoint(
        "http://ollama:11434", allow_private=True, resolver=resolver("172.18.0.5")
    )
    assert checked.url == "http://ollama:11434"
    literal = await check_endpoint("http://10.0.0.7:8000/v1", allow_private=True)
    assert literal.addresses == ("10.0.0.7",)
    with pytest.raises(UrlRejectedError):
        await check_endpoint("https://u:p@ollama:11434", allow_private=True)

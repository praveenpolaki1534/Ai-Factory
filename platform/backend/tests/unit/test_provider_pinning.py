"""A custom model provider base URL is reached only at its checked addresses (09 SC-29;
P10 slice 8).

``llm.test`` does not resolve (every lookup fails and is recorded, the fixture shared with
:mod:`tests.unit.test_pinned_http`); the check's resolver answers loopback. The connection test
(probe) and a cached provider adapter both reach a local server standing in for the Models API,
so they used the checked address. The adapter is checked again after ``PIN_TTL_S``: the same
answer keeps it, a new answer builds a new pinned adapter, a refused answer takes the target
out, and a replaced adapter is closed once no call can still be using it.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from aifp.core.netguard import CheckedUrl
from aifp.core.sealing import Sealer, aad, generate_key_pair_pem, keyring_from_pems, load_public_key
from aifp.llm.models import CREDENTIAL_PURPOSE, CREDENTIALS_TABLE
from aifp.llm.probe import ProviderProbe
from aifp.llm.providers import PIN_TTL_S, RETIRED_CLOSE_S, CredentialProviders
from aifp.llm.router import Candidate
from aifp.llm.types import ProviderUnavailable
from tests.unit.test_pinned_http import no_dns_for_test_hosts  # noqa: F401 - the fixture

KEY = "sk-ant-test-" + "k" * 24  # the shape of a key, not a real one
MODELS = {"data": [], "has_more": False, "first_id": None, "last_id": None}


class _Models(BaseHTTPRequestHandler):
    seen: list[tuple[str, str, str]]

    def do_GET(self) -> None:
        auth = self.headers.get("Authorization", "")
        self.seen.append((self.path, self.headers.get("Host", ""), auth))
        body = json.dumps(MODELS).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture
def models_api() -> Iterator[tuple[int, list[tuple[str, str, str]]]]:
    seen: list[tuple[str, str, str]] = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("H", (_Models,), {"seen": seen}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1], seen
    finally:
        server.shutdown()
        server.server_close()


async def test_the_connection_test_is_pinned(
    models_api: tuple[int, list[tuple[str, str, str]]],
    no_dns_for_test_hosts: list[str],  # noqa: F811
) -> None:
    port, seen = models_api
    base_url = f"http://llm.test:{port}"
    checked = CheckedUrl(
        url=base_url, host="llm.test", port=port, addresses=("127.0.0.1",), private_allowed=True
    )
    outcome = await ProviderProbe()(
        kind="anthropic", api_key=KEY, base_url=base_url, checked=checked
    )
    assert outcome.result == "valid", outcome
    assert [(path.split("?")[0], host) for path, host, _ in seen] == [
        ("/v1/models", f"llm.test:{port}")
    ]
    assert no_dns_for_test_hosts == []


class _Providers(CredentialProviders):
    """The registry with the credential row given, instead of read from the database."""

    row: Any = None

    async def _credential(self, provider_id: Any, organization_id: Any) -> Any:
        return self.row


async def test_a_cached_adapter_is_pinned_and_checked_again(
    models_api: tuple[int, list[tuple[str, str, str]]],
    no_dns_for_test_hosts: list[str],  # noqa: F811
) -> None:
    port, seen = models_api
    private_pem, public_pem = generate_key_pair_pem()
    org, credential_id = uuid4(), uuid4()
    sealed = Sealer(load_public_key(public_pem), 1).seal(
        KEY,
        aad(organization_id=org, table=CREDENTIALS_TABLE, record_id=credential_id,
            purpose=CREDENTIAL_PURPOSE),
    )  # fmt: skip
    answers: list[list[str] | Exception] = []
    asked: list[str] = []

    async def resolver(host: str, _port: int) -> list[str]:
        asked.append(host)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    now = [1000.0]
    registry = _Providers(
        system_sessions=cast(Any, None), keyring=keyring_from_pems(private_pem, 1),
        allow_private_urls=True, resolver=resolver, clock=lambda: now[0],
    )  # fmt: skip
    registry.row = SimpleNamespace(
        id=credential_id, organization_id=org, status="valid",
        rotated_at=datetime(2026, 1, 1, tzinfo=UTC),
        base_url=f"http://llm.test:{port}", is_internal_endpoint=True,
        ciphertext=sealed.ciphertext, nonce=sealed.nonce, wrapped_dek=sealed.wrapped_dek,
        kek_id=sealed.kek_id,
    )  # fmt: skip
    candidate = cast(
        Candidate,
        SimpleNamespace(provider_key="anthropic", provider_id=uuid4(),
                        model_config_id=uuid4(), model_id="claude-test"),
    )  # fmt: skip

    # The first call checks the URL once and pins the adapter to the answer.
    answers.append(["127.0.0.1"])
    first = await registry.provider(candidate, org)
    await first._client.models.list(limit=1)  # type: ignore[attr-defined]
    assert asked == ["llm.test"]
    assert [(host, auth) for _, host, auth in seen] == [(f"llm.test:{port}", f"Bearer {KEY}")]
    assert no_dns_for_test_hosts == []

    # Within the TTL: the same adapter, no lookup.
    now[0] += PIN_TTL_S - 1
    assert await registry.provider(candidate, org) is first
    assert asked == ["llm.test"]

    # After it, checked again; the same answer keeps the adapter.
    now[0] += 2
    answers.append(["127.0.0.1"])
    assert await registry.provider(candidate, org) is first
    assert len(asked) == 2

    # A new answer builds an adapter pinned to it; the old one waits to be closed.
    now[0] += PIN_TTL_S + 1
    answers.append(["127.0.0.1", "::1"])
    second = await registry.provider(candidate, org)
    assert second is not first
    assert [a for _, a in registry._retired] == [first]

    # A refused answer takes the target out (and drops the cached adapter).
    now[0] += PIN_TTL_S + 1
    answers.append(OSError("no such host"))
    with pytest.raises(ProviderUnavailable):
        await registry.provider(candidate, org)
    assert registry._cache == {}
    assert [a for _, a in registry._retired] == [first, second]

    # Once no call can still be using them, replaced adapters are closed.
    now[0] += RETIRED_CLOSE_S + 1
    answers.append(["127.0.0.1"])
    third = await registry.provider(candidate, org)
    await third._client.models.list(limit=1)  # type: ignore[attr-defined]
    assert registry._retired == []
    assert first._client.is_closed()  # type: ignore[attr-defined]
    assert second._client.is_closed()  # type: ignore[attr-defined]
    assert len(seen) == 2
    assert no_dns_for_test_hosts == []
    await registry.aclose()

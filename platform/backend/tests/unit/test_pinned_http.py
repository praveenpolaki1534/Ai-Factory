"""Plugin calls connect only to the addresses the endpoint check returned (09 SC-29; P10 slice 7).

The hosts here (``plugin.test``, ``mcp.test``) do not resolve: every DNS lookup of them fails.
A call still reaches the local server, which proves the connection used the checked address and
never asked DNS a second time, the gap a rebinding DNS server would use. With TLS, the
certificate is still verified against the host name. Real local HTTP, HTTPS and MCP servers.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import socket
import ssl
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import httpx2
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from aifp.agents import mcp_client, org_plugins
from aifp.agents.plugin_calls import HttpPluginCaller
from aifp.core.netguard import CheckedUrl
from aifp.core.pinned_http import pinned_transport, pinned_transport_v2
from aifp.tools.plugin_tools import PluginCallContext, PluginCallError, PluginToolSpec

UNRESOLVABLE = {"plugin.test", "mcp.test", "other.test", "llm.test"}


@pytest.fixture(autouse=True)
def no_dns_for_test_hosts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Any lookup of the test hosts fails, and is recorded."""
    looked_up: list[str] = []
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        name = host.decode() if isinstance(host, bytes) else str(host)
        if name.lower() in UNRESOLVABLE:
            looked_up.append(name)
            raise socket.gaierror(socket.EAI_NONAME, "not resolvable in this test")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return looked_up


class _Handler(BaseHTTPRequestHandler):
    hosts: list[str]

    def _answer(self) -> None:
        self.hosts.append(self.headers.get("Host", ""))
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        body = b'{"answer": "from the checked address"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _answer  # noqa: N815 - http.server's naming
    do_POST = _answer  # noqa: N815

    def log_message(self, *_: Any) -> None:
        pass


def _serve(context: ssl.SSLContext | None = None) -> tuple[ThreadingHTTPServer, list[str]]:
    hosts: list[str] = []
    handler = type("Handler", (_Handler,), {"hosts": hosts})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    if context is not None:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, hosts


@pytest.fixture
def http_server() -> Iterator[tuple[int, list[str]]]:
    server, hosts = _serve()
    try:
        yield server.server_address[1], hosts
    finally:
        server.shutdown()
        server.server_close()


def _checked(scheme: str, host: str, port: int, *addresses: str) -> CheckedUrl:
    return CheckedUrl(
        url=f"{scheme}://{host}:{port}/tool", host=host, port=port,
        addresses=addresses or ("127.0.0.1",),
    )  # fmt: skip


async def test_the_connection_goes_to_the_checked_address(
    http_server: tuple[int, list[str]], no_dns_for_test_hosts: list[str]
) -> None:
    port, hosts = http_server
    checked = _checked("http", "plugin.test", port)
    async with httpx.AsyncClient(transport=pinned_transport(checked, allow_private=True)) as c:
        answer = await c.post(checked.url, json={"q": 1})
    assert answer.json() == {"answer": "from the checked address"}
    assert hosts == [f"plugin.test:{port}"]  # the request still names the host
    assert no_dns_for_test_hosts == []  # and DNS was never asked again

    # The same through httpx2, the MCP SDK's client.
    async with httpx2.AsyncClient(transport=pinned_transport_v2(checked, allow_private=True)) as c:
        assert (await c.get(checked.url)).status_code == 200
    assert no_dns_for_test_hosts == []


async def test_another_host_and_a_blocked_address_are_refused(
    http_server: tuple[int, list[str]],
) -> None:
    port, hosts = http_server
    checked = _checked("http", "plugin.test", port)
    async with httpx.AsyncClient(transport=pinned_transport(checked, allow_private=True)) as c:
        with pytest.raises(httpx.ConnectError, match="not to the checked host"):
            await c.get(f"http://other.test:{port}/")  # a redirect target, say
    async with httpx2.AsyncClient(transport=pinned_transport_v2(checked, allow_private=True)) as c:
        with pytest.raises(httpx2.ConnectError, match="not to the checked host"):
            await c.get(f"http://other.test:{port}/")
    # Loopback is only for endpoints allowed to be private.
    async with httpx.AsyncClient(transport=pinned_transport(checked, allow_private=False)) as c:
        with pytest.raises(httpx.ConnectError, match="no permitted address"):
            await c.get(checked.url)
    assert hosts == []


def _certificates(tmp_path: Path) -> tuple[ssl.SSLContext, dict[str, ssl.SSLContext]]:
    """A test CA the client trusts, and a server context for each of two host names."""
    now = dt.datetime.now(dt.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "aifp test CA")])
    ca = (
        x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )  # fmt: skip
    client = ssl.create_default_context(cadata=ca.public_bytes(serialization.Encoding.PEM).decode())
    servers: dict[str, ssl.SSLContext] = {}
    for name in ("plugin.test", "other.test"):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
            .issuer_name(ca_name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5))
            .not_valid_after(now + dt.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
            .sign(ca_key, hashes.SHA256())
        )  # fmt: skip
        cert_file = tmp_path / f"{name}.pem"
        key_file = tmp_path / f"{name}.key"
        cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_file.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.load_cert_chain(cert_file, key_file)
        servers[name] = server
    return client, servers


async def test_tls_is_verified_against_the_host_name(tmp_path: Path) -> None:
    client, servers = _certificates(tmp_path)
    right, hosts = _serve(servers["plugin.test"])
    wrong, _ = _serve(servers["other.test"])
    try:
        checked = _checked("https", "plugin.test", right.server_address[1])
        transport = pinned_transport(checked, allow_private=True, ssl_context=client)
        async with httpx.AsyncClient(transport=transport) as c:
            assert (await c.get(checked.url)).status_code == 200
        assert hosts == [f"plugin.test:{right.server_address[1]}"]

        # Same address, a certificate for another name: refused, so the check is by name.
        checked = _checked("https", "plugin.test", wrong.server_address[1])
        transport = pinned_transport(checked, allow_private=True, ssl_context=client)
        async with httpx.AsyncClient(transport=transport) as c:
            with pytest.raises(httpx.ConnectError, match="CERTIFICATE_VERIFY_FAILED"):
                await c.get(checked.url)
    finally:
        for server in (right, wrong):
            server.shutdown()
            server.server_close()


async def test_a_plugin_call_uses_the_first_answer_only(
    http_server: tuple[int, list[str]],
    no_dns_for_test_hosts: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The caller's check resolves the host once; the connection does not resolve it again."""
    port, hosts = http_server
    answers = iter([["127.0.0.1"]])  # a rebinding server would answer differently next time
    asked: list[str] = []

    async def resolver(host: str, _port: int) -> list[str]:
        asked.append(host)
        return next(answers)

    monkeypatch.setattr(org_plugins, "resolve", resolver)
    spec = PluginToolSpec(
        name="plugin.tickets.lookup", description="", input_schema={"type": "object"},
        endpoint=f"http://plugin.test:{port}/tool", timeout_s=10, max_result_bytes=4096,
        plugin_id=uuid4(), plugin="tickets", plugin_version=1, tool="lookup", has_token=False,
    )  # fmt: skip
    context = PluginCallContext(uuid4(), uuid4(), uuid4(), 1, "backend_dev")
    caller = HttpPluginCaller(system_sessions=None, keyring=None, allow_private=True)
    assert await caller.call(spec, {}, context) == {"answer": "from the checked address"}
    assert asked == ["plugin.test"]
    assert no_dns_for_test_hosts == []
    assert hosts == [f"plugin.test:{port}"]

    # Without private destinations allowed, the check refuses the loopback answer outright.
    async def loopback(_host: str, _port: int) -> list[str]:
        return ["127.0.0.1"]

    monkeypatch.setattr(org_plugins, "resolve", loopback)
    strict = HttpPluginCaller(system_sessions=None, keyring=None, allow_private=False)
    https_spec = dataclasses.replace(spec, endpoint="https://plugin.test/tool")
    with pytest.raises(PluginCallError) as refused:
        await strict.call(https_spec, {}, context)
    assert refused.value.code == "plugin_endpoint_rejected"


@pytest.fixture
def mcp_server() -> Iterator[tuple[int, list[str]]]:
    server = MCPServer("tickets")
    hosts: list[str] = []

    @server.tool()
    def lookup_ticket(key: str) -> dict[str, str]:
        """Read a ticket by its key."""
        return {"key": key, "status": "open"}

    # The SDK's own Host check would refuse a name it does not know; this server answers any.
    inner = server.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            hosts.append(dict(scope.get("headers") or []).get(b"host", b"").decode())
        await inner(scope, receive, send)

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    runner = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=runner.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not runner.started and time.monotonic() < deadline:
        time.sleep(0.05)
    try:
        yield port, hosts
    finally:
        runner.should_exit = True
        thread.join(10)


async def test_mcp_discovery_and_calls_are_pinned(
    mcp_server: tuple[int, list[str]], no_dns_for_test_hosts: list[str]
) -> None:
    port, hosts = mcp_server
    checked = CheckedUrl(
        url=f"http://mcp.test:{port}/mcp", host="mcp.test", port=port, addresses=("127.0.0.1",)
    )
    tools = await mcp_client.discover(checked, token=None, timeout_s=15, allow_private=True)
    assert [t["name"] for t in tools] == ["lookup_ticket"]
    answer = await mcp_client.call(
        checked, "lookup_ticket", {"key": "SHOP-7"}, token=None, timeout_s=15, allow_private=True
    )
    assert answer["structured"] == {"key": "SHOP-7", "status": "open"}
    assert hosts
    assert set(hosts) == {f"mcp.test:{port}"}
    assert no_dns_for_test_hosts == []
    # A loopback address for an endpoint not allowed to be private: no connection at all.
    hosts.clear()
    with pytest.raises(mcp_client.McpError) as refused:
        await mcp_client.discover(checked, token=None, timeout_s=15, allow_private=False)
    assert refused.value.code == "mcp_unavailable"
    assert hosts == []

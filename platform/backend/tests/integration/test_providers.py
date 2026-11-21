"""Providers and sealed credentials (10 E1.7; 13 §2.22; 09 SC-14, SC-15, SC-29/42; 05 SEALED)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from aifp.core.db import tenant_transaction
from aifp.core.netguard import CheckedUrl
from aifp.core.sealing import KeyRing, UnsealError, aad, generate_key_pair_pem, load_private_key
from aifp.jobs.worker import Worker
from aifp.llm import service
from aifp.llm.probe import ProbeOutcome
from aifp.llm.service import EndpointPolicy
from aifp.main_api import create_app
from aifp.main_worker import build_worker, load_keyring
from tests.integration.conftest import ApiUser, Users, add_org_member, make_settings, owner_sql

GOOD_KEY = "sk-ant-api03-integration-0123456789-GOOD"
BAD_KEY = "sk-ant-api03-integration-0123456789-BAD"
DOWN_KEY = "sk-ant-api03-integration-0123456789-DOWN"
PUBLIC_IP = "93.184.215.14"


async def fake_resolver(host: str, _port: int) -> list[str]:
    table = {"llm-proxy.example.com": [PUBLIC_IP], "sneaky.example.com": [PUBLIC_IP, "10.1.2.3"]}
    if host not in table:
        raise OSError("unknown host")
    return table[host]


class FakeProbe:
    """Stands in for the provider; receives the unsealed key, so it proves the round trip."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str | None]] = []

    async def __call__(
        self, *, kind: str, api_key: str, base_url: str | None, checked: CheckedUrl | None = None
    ) -> ProbeOutcome:
        self.calls.append((kind, api_key, base_url))
        if base_url is not None:  # the worker passes the check's answer, for pinning
            assert checked is not None
            assert checked.url == base_url.rstrip("/")
        if api_key.endswith("GOOD"):
            return ProbeOutcome("valid", http_status=200, latency_ms=12)
        if api_key.endswith("BAD"):
            return ProbeOutcome(
                "invalid", "invalid_key", "The provider rejected the API key", 401, 9
            )
        return ProbeOutcome("unreachable", "connection_failed", "Could not connect", None, 15)


@pytest.fixture(scope="module")
def kek() -> tuple[str, str]:
    return generate_key_pair_pem()


@pytest.fixture
async def api(db_urls: tuple[str, str], kek: tuple[str, str]) -> AsyncIterator[Users]:
    app = create_app(make_settings(db_urls[0], master_public_key=SecretStr(kek[1])))
    app.state.endpoint_policy = EndpointPolicy(resolver=fake_resolver)
    app.state.credential_test_wait_s = 10.0
    factory = Users(app)
    try:
        yield factory
    finally:
        await factory.close()
        await app.state.engine.dispose()


@pytest.fixture
async def worker(
    db_urls: tuple[str, str], system_url: str, kek: tuple[str, str]
) -> AsyncIterator[tuple[Worker, FakeProbe]]:
    settings = make_settings(
        db_urls[0],
        database_system_url=SecretStr(system_url),
        master_key=SecretStr(kek[0]),
        master_public_key=SecretStr(kek[1]),
    )
    built = build_worker(settings, keyring=load_keyring(settings))
    probe = FakeProbe()
    built.context.services["provider_probe"] = probe
    try:
        yield built, probe
    finally:
        await built.system_sessions.kw["bind"].dispose()
        await built.context.app_sessions.kw["bind"].dispose()


async def with_worker(worker: Worker, call: Coroutine[Any, Any, httpx.Response]) -> httpx.Response:
    """Run the worker's claim loop while the request waits for its verdict."""
    done = asyncio.Event()

    async def pump() -> None:
        while not done.is_set():
            if await worker.run_once() == 0:
                await asyncio.sleep(0.05)

    task = asyncio.create_task(pump())
    try:
        return await call
    finally:
        done.set()
        await task


def base(user: ApiUser) -> str:
    return f"/api/v1/orgs/{user.org_id}/models"


async def anthropic_provider(user: ApiUser, **extra: Any) -> dict[str, Any]:
    response = await user.post(
        f"{base(user)}/providers", json={"kind": "anthropic", "name": "Anthropic", **extra}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def add_key(user: ApiUser, provider_id: str, key: str = GOOD_KEY) -> dict[str, Any]:
    response = await user.post(
        f"{base(user)}/providers/{provider_id}/credentials",
        json={"label": "Main key", "api_key": key},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_provider_lifecycle_and_roles(api: Users, db_urls: tuple[str, str]) -> None:
    owner = await api.register("owner@providers.test", "Providers Co")
    viewer = await api.register("viewer@providers.test")
    await add_org_member(db_urls[1], owner.org_id, viewer.id, "viewer")

    created = await anthropic_provider(owner)
    assert created["scope"] == "organization"
    assert created["connection_status"] == "not_configured"
    assert created["credential_id"] is None
    assert created["base_url"] is None
    pid = created["id"]

    listed = await viewer.get(f"{base(owner)}/providers")
    assert listed.status_code == 200
    assert [p["name"] for p in listed.json()["items"]] == ["Anthropic"]
    denied = await viewer.post(
        f"{base(owner)}/providers", json={"kind": "anthropic", "name": "Mine"}
    )
    assert denied.status_code == 403
    assert (await viewer.get(f"{base(owner)}/providers/{pid}/credentials")).status_code == 403

    duplicate = await owner.post(
        f"{base(owner)}/providers", json={"kind": "anthropic", "name": "Anthropic"}
    )
    assert duplicate.status_code == 409

    fetched = await owner.get(f"{base(owner)}/providers/{pid}")
    etag = fetched.headers["ETag"]
    patched = await owner.patch(
        f"{base(owner)}/providers/{pid}",
        json={"name": "Anthropic (prod)", "status": "disabled", "config": {"timeout_s": 30}},
        headers={"If-Match": etag},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "disabled"
    assert patched.json()["config"] == {"timeout_s": 30}
    stale = await owner.patch(
        f"{base(owner)}/providers/{pid}", json={"name": "x"}, headers={"If-Match": etag}
    )
    assert stale.status_code == 412

    assert (await owner.delete(f"{base(owner)}/providers/{pid}")).status_code == 204
    assert (await owner.get(f"{base(owner)}/providers/{pid}")).status_code == 404
    actions = await owner_sql(
        db_urls[1],
        "SELECT action FROM audit_logs WHERE target_type = 'model_provider' ORDER BY id",
    )
    assert [a[0] for a in actions] == ["provider.create", "provider.update", "provider.delete"]


async def test_endpoint_rules(api: Users) -> None:
    owner = await api.register("ssrf@providers.test", "Endpoint Co")
    url = f"{base(owner)}/providers"

    async def create(**body: Any) -> httpx.Response:
        return await owner.post(url, json={"kind": "anthropic", "name": "P", **body})

    proxied = await create(base_url="https://LLM-Proxy.example.com/")
    assert proxied.status_code == 201, proxied.text
    assert proxied.json()["base_url"] == "https://llm-proxy.example.com"
    await owner.delete(f"{url}/{proxied.json()['id']}")

    rejected = {
        "http://llm-proxy.example.com": "url_rejected.scheme",
        "https://169.254.169.254/latest": "url_rejected.ip_literal",
        "https://sneaky.example.com": "url_rejected.private_address",
        "https://nowhere.example.com": "url_rejected.unresolvable",
        "https://key:secret@llm-proxy.example.com": "url_rejected.credentials_in_url",
    }
    for candidate, error_type in rejected.items():
        response = await create(base_url=candidate)
        assert response.status_code == 422, candidate
        assert response.json()["errors"][0]["type"] == error_type
        assert "secret" not in response.text

    internal = await create(base_url="http://ollama:11434", is_internal_endpoint=True)
    assert internal.status_code == 422
    assert internal.json()["errors"][0]["loc"] == ["body", "is_internal_endpoint"]

    compat = await owner.post(url, json={"kind": "openai_compatible", "name": "Compat"})
    assert compat.status_code == 422
    leaked = await create(config={"default_headers": {"Authorization": "Bearer sk-ant-xxxx"}})
    assert leaked.status_code == 422
    assert "sk-ant" not in leaked.text


async def test_credentials_are_sealed_and_write_only(
    api: Users, db_urls: tuple[str, str], kek: tuple[str, str]
) -> None:
    owner = await api.register("keys@providers.test", "Keys Co")
    provider = await anthropic_provider(owner)
    pid = provider["id"]

    too_short = await owner.post(
        f"{base(owner)}/providers/{pid}/credentials",
        json={"label": "x", "api_key": "sk-ant-short"},
    )
    assert too_short.status_code == 422
    assert "sk-ant-short" not in too_short.text

    credential = await add_key(owner, pid)
    assert credential["status"] == "untested"
    assert credential["connection_status"] == "untested"
    assert credential["fingerprint"].startswith("…GOOD ")
    assert credential["last_error"] is None
    assert "api_key" not in credential
    cid = credential["id"]

    listed = await owner.get(f"{base(owner)}/providers/{pid}/credentials")
    assert [c["id"] for c in listed.json()["items"]] == [cid]
    providers = (await owner.get(f"{base(owner)}/providers")).json()["items"]
    assert providers[0]["credential_id"] == cid
    assert providers[0]["connection_status"] == "untested"
    for response in (listed, await owner.get(f"{base(owner)}/providers")):
        assert GOOD_KEY not in response.text

    # The row holds ciphertext only, and it opens with the worker's key and this row's AAD.
    [row] = await owner_sql(
        db_urls[1],
        "SELECT ciphertext, nonce, wrapped_dek, kek_id, organization_id FROM provider_credentials",
    )
    ciphertext, nonce, wrapped, kek_id, org = row
    assert GOOD_KEY.encode() not in bytes(ciphertext)
    assert (len(bytes(nonce)), kek_id) == (12, 1)
    ring = KeyRing({1: load_private_key(kek[0])})
    sealed = {
        "ciphertext": bytes(ciphertext),
        "nonce": bytes(nonce),
        "wrapped_dek": bytes(wrapped),
        "kek_id": kek_id,
    }
    own_aad = aad(
        organization_id=org,
        table="provider_credentials",
        record_id=UUID(cid),
        purpose="provider_credential",
    )
    assert ring.unseal(**sealed, associated_data=own_aad) == GOOD_KEY
    with pytest.raises(UnsealError):
        ring.unseal(**sealed, associated_data=own_aad.replace(b"provider_credential", b"other"))

    second = await owner.post(
        f"{base(owner)}/providers/{pid}/credentials",
        json={"label": "Second", "api_key": BAD_KEY},
    )
    assert second.status_code == 409
    assert second.json()["context"] == {"credential_id": cid}

    queued = await owner_sql(
        db_urls[1], "SELECT job_type, payload->>'credential_id', status FROM jobs"
    )
    assert queued == [("credential_test", cid, "queued")]
    assert GOOD_KEY not in str(await owner_sql(db_urls[1], "SELECT payload FROM jobs"))

    rotated = await owner.post(
        f"{base(owner)}/credentials/{cid}/rotate", json={"api_key": DOWN_KEY}
    )
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["fingerprint"].startswith("…DOWN ")
    assert rotated.json()["rotated_at"] is not None
    assert rotated.json()["status"] == "untested"
    jobs = await owner_sql(db_urls[1], "SELECT count(*) FROM jobs WHERE status = 'queued'")
    assert jobs == [(2,)]  # the rotated key gets its own test

    assert (await owner.delete(f"{base(owner)}/credentials/{cid}")).status_code == 204
    assert await owner_sql(db_urls[1], "SELECT count(*) FROM provider_credentials") == [(0,)]
    audit = await owner_sql(
        db_urls[1],
        "SELECT action, details::text FROM audit_logs "
        "WHERE target_type = 'provider_credential' ORDER BY id",
    )
    assert [a[0] for a in audit] == ["credential.create", "credential.rotate", "credential.delete"]
    for _action, details in audit:
        assert GOOD_KEY not in details
        assert DOWN_KEY not in details


async def test_sealed_columns_are_not_readable_by_the_app_role(
    db_urls: tuple[str, str],
) -> None:
    """05 §1.1 SEALED() grants, checked over every table so new sealed columns are covered."""
    rows = await owner_sql(
        db_urls[1],
        """
        SELECT c.table_name, c.column_name,
               has_column_privilege('aifp_app', format('%I', c.table_name), c.column_name,
                                    'SELECT'),
               has_column_privilege('aifp_readonly', format('%I', c.table_name), c.column_name,
                                    'SELECT'),
               has_column_privilege('aifp_system', format('%I', c.table_name), c.column_name,
                                    'SELECT')
        FROM information_schema.columns c
        WHERE c.table_schema = 'public'
          AND c.column_name ~ '(^|_)(ciphertext|nonce|wrapped_dek)$'
        ORDER BY 1, 2
        """,
    )
    sealed = {(t, c) for t, c, *_ in rows}
    assert {
        ("provider_credentials", "ciphertext"),
        ("provider_credentials", "nonce"),
        ("provider_credentials", "wrapped_dek"),
    } <= sealed
    for table, column, app, readonly, system in rows:
        assert (app, readonly, system) == (False, False, True), f"{table}.{column}"
    readable = await owner_sql(
        db_urls[1],
        "SELECT has_column_privilege('aifp_app', 'provider_credentials', col, 'SELECT') "
        "FROM unnest(ARRAY['id','label','fingerprint','kek_id','status','last_error']) AS col",
    )
    assert all(r[0] for r in readable)

    engine = create_async_engine(db_urls[0])
    try:
        async with engine.connect() as conn:
            with pytest.raises(Exception, match="permission denied"):
                await conn.execute(text("SELECT ciphertext FROM provider_credentials"))
            await conn.rollback()
            with pytest.raises(Exception, match="permission denied"):
                await conn.execute(text("SELECT * FROM provider_credentials"))
    finally:
        await engine.dispose()


async def test_a_credential_cannot_point_at_another_tenants_provider(
    db_urls: tuple[str, str],
) -> None:
    app_url, owner_url = db_urls
    await owner_sql(
        owner_url,
        "INSERT INTO organizations (id, name, slug) VALUES "
        "('00000000-0000-7000-8000-0000000000a1', 'A', 'org-a'), "
        "('00000000-0000-7000-8000-0000000000b1', 'B', 'org-b')",
    )
    await owner_sql(
        owner_url,
        "INSERT INTO model_providers (id, organization_id, kind, name) VALUES "
        "('00000000-0000-7000-8000-0000000000b9', '00000000-0000-7000-8000-0000000000b1', "
        "'anthropic', 'B provider')",
    )
    engine = create_async_engine(app_url)
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(
                    "SELECT set_config('app.org_id', '00000000-0000-7000-8000-0000000000a1', false)"
                )
            )
            assert (await conn.execute(text("SELECT count(*) FROM model_providers"))).scalar() == 0
            with pytest.raises(Exception, match="not visible to this organization"):
                await conn.execute(
                    text(
                        "INSERT INTO provider_credentials (id, organization_id, provider_id, "
                        "label, ciphertext, nonce, wrapped_dek, kek_id, fingerprint) VALUES "
                        "('00000000-0000-7000-8000-0000000000c1', "
                        "'00000000-0000-7000-8000-0000000000a1', "
                        "'00000000-0000-7000-8000-0000000000b9', 'x', '\\x00', "
                        "'\\x000000000000000000000000', '\\x00', 1, 'f')"
                    )
                )
    finally:
        await engine.dispose()


async def test_connection_test_end_to_end(
    api: Users, worker: tuple[Worker, FakeProbe], db_urls: tuple[str, str]
) -> None:
    the_worker, probe = worker
    owner = await api.register("e2e@providers.test", "E2E Co")
    provider = await anthropic_provider(owner)
    credential = await add_key(owner, provider["id"], GOOD_KEY)
    cid = credential["id"]

    tested = await with_worker(the_worker, owner.post(f"{base(owner)}/credentials/{cid}/test"))
    assert tested.status_code == 200, tested.text
    body = tested.json()
    assert body["status"] == "valid"
    assert body["connection_status"] == "connected"
    assert body["latency_ms"] == 12
    assert body["error"] is None
    assert body["tested_at"] is not None
    # The worker unsealed exactly the key that was stored (real crypto, fake provider).
    assert probe.calls[-1] == ("anthropic", GOOD_KEY, None)
    provider_row = (await owner.get(f"{base(owner)}/providers")).json()["items"][0]
    assert provider_row["connection_status"] == "connected"

    await owner.post(f"{base(owner)}/credentials/{cid}/rotate", json={"api_key": BAD_KEY})
    invalid = await with_worker(the_worker, owner.post(f"{base(owner)}/credentials/{cid}/test"))
    assert invalid.json()["status"] == "invalid"
    assert invalid.json()["connection_status"] == "invalid_key"
    assert invalid.json()["error"]["code"] == "invalid_key"

    await owner.post(f"{base(owner)}/credentials/{cid}/rotate", json={"api_key": DOWN_KEY})
    down = await with_worker(the_worker, owner.post(f"{base(owner)}/credentials/{cid}/test"))
    assert down.json()["status"] == "unreachable"
    stored = (await owner.get(f"{base(owner)}/providers/{provider['id']}/credentials")).json()
    assert stored["items"][0]["status"] == "untested"  # unreachable says nothing about the key
    assert stored["items"][0]["connection_status"] == "unreachable"

    outcomes = await owner_sql(
        db_urls[1],
        "SELECT outcome, details->>'result', actor_id FROM audit_logs "
        "WHERE action = 'credential.test' ORDER BY id",
    )
    assert [(o, r) for o, r, _ in outcomes][-3:] == [
        ("success", "valid"),
        ("failure", "invalid"),
        ("failure", "unreachable"),
    ]
    assert {a for *_, a in outcomes} == {str(owner.id)}
    all_text = str(await owner_sql(db_urls[1], "SELECT details, payload FROM audit_logs, jobs"))
    for key in (GOOD_KEY, BAD_KEY, DOWN_KEY):
        assert key not in all_text


async def test_a_verdict_for_a_replaced_key_is_discarded(api: Users) -> None:
    owner = await api.register("stale@providers.test", "Stale Co")
    provider = await anthropic_provider(owner)
    cid = UUID((await add_key(owner, provider["id"]))["id"])
    sessions = api.app.state.sessionmaker
    async with sessions() as session, tenant_transaction(session, user_id=owner.id):
        before = await service.get_credential(
            session, user_id=owner.id, org_id=owner.org_id, credential_id=cid
        )
    await owner.post(f"{base(owner)}/credentials/{cid}/rotate", json={"api_key": BAD_KEY})
    async with (
        sessions() as session,
        tenant_transaction(session, user_id=owner.id, org_id=owner.org_id),
    ):
        stored = await service.record_test_result(
            session,
            org_id=owner.org_id,
            credential=before,
            result="valid",
            error=None,
            latency_ms=5,
        )
    assert stored is False
    items = (await owner.get(f"{base(owner)}/providers/{provider['id']}/credentials")).json()
    assert items["items"][0]["status"] == "untested"


async def test_without_a_worker_the_test_is_pending(api: Users) -> None:
    api.app.state.credential_test_wait_s = 0.6
    owner = await api.register("pending@providers.test", "Pending Co")
    provider = await anthropic_provider(owner)
    credential = await add_key(owner, provider["id"])
    response = await owner.post(f"{base(owner)}/credentials/{credential['id']}/test")
    assert response.status_code == 202
    assert response.json()["status"] == "pending"
    assert response.json()["tested_at"] is None


async def test_other_kinds_have_no_connection_test_yet(
    api: Users, db_urls: tuple[str, str]
) -> None:
    owner = await api.register("openai@providers.test", "OpenAI Co")
    created = await owner.post(
        f"{base(owner)}/providers", json={"kind": "openai", "name": "OpenAI"}
    )
    credential = await add_key(owner, created.json()["id"], "sk-proj-integration-0123456789-GOOD")
    assert await owner_sql(db_urls[1], "SELECT count(*) FROM jobs") == [(0,)]
    response = await owner.post(f"{base(owner)}/credentials/{credential['id']}/test")
    assert response.status_code == 501
    assert response.json()["code"] == "not_implemented"


async def test_platform_providers_are_shared_and_read_only(
    api: Users, db_urls: tuple[str, str]
) -> None:
    await owner_sql(
        db_urls[1],
        "INSERT INTO model_providers (id, organization_id, kind, name) VALUES "
        "('00000000-0000-7000-8000-0000000000f1', NULL, 'anthropic', 'Anthropic (platform)')",
    )
    try:
        alice = await api.register("alice@platform.test", "Alice Co")
        bob = await api.register("bob@platform.test", "Bob Co")
        pid = "00000000-0000-7000-8000-0000000000f1"
        for user in (alice, bob):
            [item] = (await user.get(f"{base(user)}/providers")).json()["items"]
            assert (item["scope"], item["connection_status"]) == ("platform", "not_configured")
        assert (
            await alice.patch(f"{base(alice)}/providers/{pid}", json={"name": "x"})
        ).status_code == 403
        assert (await alice.delete(f"{base(alice)}/providers/{pid}")).status_code == 403

        # Each organization brings its own key for the shared provider.
        await add_key(alice, pid)
        alice_view = (await alice.get(f"{base(alice)}/providers")).json()["items"][0]
        bob_view = (await bob.get(f"{base(bob)}/providers")).json()["items"][0]
        assert alice_view["connection_status"] == "untested"
        assert bob_view["connection_status"] == "not_configured"
        assert (await bob.get(f"{base(bob)}/providers/{pid}/credentials")).json()["items"] == []
    finally:
        await owner_sql(db_urls[1], "TRUNCATE model_providers CASCADE")


async def test_ts_q_provider_endpoints_are_invisible_across_orgs(api: Users) -> None:
    alice = await api.register("alice@tsq-models.test", "Alpha Models")
    mallory = await api.register("mallory@tsq-models.test", "Mallet Models")
    provider = await anthropic_provider(alice)
    credential = await add_key(alice, provider["id"])
    a = base(alice)
    pid, cid = provider["id"], credential["id"]
    attempts = [
        await mallory.get(f"{a}/providers"),
        await mallory.post(f"{a}/providers", json={"kind": "anthropic", "name": "x"}),
        await mallory.get(f"{a}/providers/{pid}"),
        await mallory.patch(f"{a}/providers/{pid}", json={"name": "pwned"}),
        await mallory.delete(f"{a}/providers/{pid}"),
        await mallory.get(f"{a}/providers/{pid}/credentials"),
        await mallory.post(
            f"{a}/providers/{pid}/credentials", json={"label": "x", "api_key": GOOD_KEY}
        ),
        await mallory.post(f"{a}/credentials/{cid}/rotate", json={"api_key": GOOD_KEY}),
        await mallory.post(f"{a}/credentials/{cid}/test"),
        await mallory.delete(f"{a}/credentials/{cid}"),
        # Mallory's own org: Alice's provider and credential ids do not exist there either.
        await mallory.get(f"{base(mallory)}/providers/{pid}"),
        await mallory.post(
            f"{base(mallory)}/providers/{pid}/credentials",
            json={"label": "x", "api_key": GOOD_KEY},
        ),
        await mallory.post(f"{base(mallory)}/credentials/{cid}/test"),
        await mallory.delete(f"{base(mallory)}/credentials/{cid}"),
    ]
    assert [r.status_code for r in attempts] == [404] * len(attempts)
    mine = await alice.get(f"{a}/providers/{pid}/credentials")
    assert [c["id"] for c in mine.json()["items"]] == [cid]

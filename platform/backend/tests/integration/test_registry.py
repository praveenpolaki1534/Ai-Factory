"""Model registry, routing policies and ledger grants (P2 E2.4; 05 §4.6; 06 §5, §8, §9; 13 §2.22,
§2.26)."""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from aifp.core.db import create_sessionmaker
from aifp.llm.seed.loader import SeedReport, apply_seed
from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql

SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
OPUS_PRICES = {
    "input": "4.00",
    "output": "20.00",
    "cache_read": "0.20",
    "cache_write_5m": "5.00",
    "cache_write_1h": "8.00",
}


async def seed(system_url: str) -> SeedReport:
    engine = create_async_engine(system_url, pool_size=1, max_overflow=0)
    try:
        async with create_sessionmaker(engine)() as session, session.begin():
            return await apply_seed(session)
    finally:
        await engine.dispose()


async def make_platform_admin(owner_url: str, user: ApiUser) -> None:
    await owner_sql(
        owner_url, "UPDATE users SET is_platform_admin = true WHERE id = :u", {"u": user.id}
    )


async def models_by_id(user: ApiUser) -> dict[str, dict[str, Any]]:
    response = await user.get(f"/api/v1/orgs/{user.org_id}/models")
    assert response.status_code == 200, response.text
    return {m["model_id"]: m for m in response.json()["items"]}


async def verify(user: ApiUser, path: str, prices: dict[str, str] | None = None) -> Any:
    return await user.post(
        f"{path}/verify-pricing",
        json={"source_url": SOURCE, "prices": prices or OPUS_PRICES, "confirm": True},
    )


async def test_seed_is_idempotent_and_never_overwrites_admin_edits(
    db_urls: tuple[str, str], system_url: str
) -> None:
    first = await seed(system_url)
    assert first.providers_created == ["Anthropic"]
    assert sorted(first.models_created) == [
        "claude-fable-5-1",
        "claude-haiku-5-5",
        "claude-opus-5-5",
        "claude-sonnet-5-5",
    ]
    assert first.routing_policy_created is True

    await owner_sql(
        db_urls[1],
        "UPDATE model_configurations SET price_input_per_mtok = 3.5, enabled = false "
        "WHERE model_id = 'claude-opus-5-5'",
    )
    again = await seed(system_url)
    assert again.providers_created == []
    assert again.models_created == []
    assert len(again.models_kept) == 4
    assert again.routing_policy_created is False
    rows = await owner_sql(
        db_urls[1],
        "SELECT model_id, price_input_per_mtok, enabled, pricing_status, "
        "capabilities->>'forced_tool_choice', capabilities->>'default_effort' "
        "FROM model_configurations ORDER BY model_id",
    )
    by_id = {row[0]: row for row in rows}
    assert str(by_id["claude-opus-5-5"][1]) == "3.500000"  # the admin edit survived
    assert by_id["claude-opus-5-5"][2] is False
    assert by_id["claude-fable-5-1"][2] is False  # admin opt-in only
    assert {row[3] for row in rows} == {"unverified"}
    assert by_id["claude-haiku-5-5"][4] == "true"  # adapter capability table
    assert by_id["claude-sonnet-5-5"][5] == "high"
    policies = await owner_sql(
        db_urls[1],
        "SELECT version, is_active, jsonb_array_length(rules->'downgradable_task_types') "
        "FROM routing_policies WHERE organization_id IS NULL",
    )
    assert [tuple(p) for p in policies] == [(1, True, 5)]


async def test_orgs_see_platform_models_but_cannot_change_them(
    users: Users, system_url: str
) -> None:
    await seed(system_url)
    alice = await users.register("alice@registry.test", "Alpha")
    models = await models_by_id(alice)
    assert set(models) == {
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "claude-fable-5-1",
    }
    opus = models["claude-opus-5-5"]
    assert opus["scope"] == "platform"
    assert opus["provider"]["kind"] == "anthropic"
    assert opus["prices"] == {
        "input": "4.000000",
        "output": "20.000000",
        "cache_read": "0.200000",
        "cache_write_5m": "5.000000",
        "cache_write_1h": "8.000000",
    }
    assert opus["pricing_status"] == "unverified"
    assert opus["price_derived"] == ["cache_write_5m", "cache_write_1h"]
    assert opus["capabilities"]["refusal_fallbacks"] is True
    haiku = models["claude-haiku-5-5"]
    assert haiku["price_tiers"][0]["above_prompt_tokens"] == 100000
    assert haiku["price_tiers"][0]["input"] == "0.500000"
    assert models["claude-fable-5-1"]["requires_retention_days"] == 30

    path = f"/api/v1/orgs/{alice.org_id}/models/{opus['id']}"
    assert (await alice.get(path)).headers["etag"]
    assert (await alice.patch(path, json={"priority": 1})).status_code == 403
    assert (await verify(alice, path)).status_code == 403
    assert (await alice.get("/api/v1/admin/models")).status_code == 403


async def test_platform_admin_verifies_pricing_and_unverified_models_cannot_be_enabled(
    users: Users, db_urls: tuple[str, str], system_url: str
) -> None:
    await seed(system_url)
    root = await users.register("root@registry.test", "Platform Ops")
    await make_platform_admin(db_urls[1], root)
    models = {m["model_id"]: m for m in (await root.get("/api/v1/admin/models")).json()["items"]}
    opus_path = f"/api/v1/admin/models/{models['claude-opus-5-5']['id']}"

    bad = [
        {"source_url": SOURCE, "prices": OPUS_PRICES, "confirm": False},
        {"source_url": "http://example.com/prices", "prices": OPUS_PRICES, "confirm": True},
        {"source_url": SOURCE, "prices": {"output": "20"}, "confirm": True},
        {"source_url": SOURCE, "prices": {"input": "-1", "output": "1"}, "confirm": True},
    ]
    for body in bad:
        response = await root.post(f"{opus_path}/verify-pricing", json=body)
        assert response.status_code == 422, (body, response.text)

    verified = await verify(root, opus_path)
    assert verified.status_code == 200, verified.text
    body = verified.json()
    assert body["pricing_status"] == "verified"
    assert body["pricing_verified_by"] == str(root.id)
    assert body["pricing_source_url"] == SOURCE
    assert body["price_derived"] == []

    # Changing a price resets verification; enabling an unverified model is refused.
    changed = await root.patch(opus_path, json={"prices": {"output": "21.00"}})
    assert changed.json()["pricing_status"] == "unverified"
    assert changed.json()["enabled"] is True  # still on; routing excludes unverified models
    off = await root.patch(opus_path, json={"enabled": False})
    assert off.status_code == 200
    refused = await root.patch(opus_path, json={"enabled": True})
    assert refused.status_code == 409
    assert refused.json()["code"] == "pricing_unverified"
    assert (await verify(root, opus_path)).status_code == 200
    assert (await root.patch(opus_path, json={"enabled": True})).json()["enabled"] is True

    # A stale verification (> 90 days) reads as stale.
    await owner_sql(
        db_urls[1],
        "UPDATE model_configurations SET pricing_verified_at = now() - interval '91 days' "
        "WHERE model_id = 'claude-opus-5-5'",
    )
    stale = (await root.get("/api/v1/admin/models")).json()["items"]
    assert {m["model_id"]: m["pricing_status"] for m in stale}["claude-opus-5-5"] == "stale"

    audit = await owner_sql(
        db_urls[1],
        "SELECT action, organization_id FROM audit_logs "
        "WHERE target_type = 'model_configuration' ORDER BY id",
    )
    assert [row[0] for row in audit] == [
        "model.verify_pricing",
        "model.update",
        "model.update",
        "model.verify_pricing",
        "model.update",
    ]
    assert {row[1] for row in audit} == {None}  # platform rows audit at platform level

    # A platform admin's API token never has platform rights; neither does a normal user.
    token = await root.post(
        "/api/v1/auth/tokens",
        json={"name": "ops", "organization_id": str(root.org_id), "scopes": ["admin"]},
    )
    bearer = users.client()
    bearer.headers["Authorization"] = f"Bearer {token.json()['token']}"
    assert (await bearer.get("/api/v1/admin/models")).status_code == 403
    await owner_sql(
        db_urls[1], "UPDATE users SET is_platform_admin = false WHERE id = :u", {"u": root.id}
    )
    assert (await root.get("/api/v1/admin/models")).status_code == 403  # re-read every request


async def test_org_models_lifecycle_roles_and_tenant_isolation(
    users: Users, db_urls: tuple[str, str], system_url: str
) -> None:
    await seed(system_url)
    alice = await users.register("alice@orgmodels.test", "Alpha")
    bob = await users.register("bob@orgmodels.test")
    mallory = await users.register("mallory@orgmodels.test", "Mallet")
    await add_org_member(db_urls[1], alice.org_id, bob.id, "member")
    anthropic = (await models_by_id(alice))["claude-opus-5-5"]["provider"]["id"]
    base = f"/api/v1/orgs/{alice.org_id}/models"
    new_model = {
        "provider_id": anthropic,
        "model_id": "claude-sonnet-5",
        "display_name": "Claude Sonnet 5",
        "tier_eligibility": ["t2_balanced"],
        "max_input_tokens": 1000000,
        "max_output_tokens": 128000,
        "prices": {"input": "2", "output": "10"},
    }

    created = await alice.post(base, json=new_model)
    assert created.status_code == 201, created.text
    model = created.json()
    assert model["scope"] == "organization"
    assert model["enabled"] is False
    assert model["pricing_status"] == "unverified"
    assert model["capabilities"]["tools"] is False  # unknown model: conservative flags
    assert (await alice.post(base, json=new_model)).status_code == 409
    invalid = [
        {**new_model, "tier_eligibility": []},
        {**new_model, "tier_eligibility": ["t2_balanced", "t2_balanced"]},
        {**new_model, "model_id": "has space"},
        {**new_model, "capabilities": {"teleport": True}},
    ]
    for body in invalid:
        assert (await alice.post(base, json=body)).status_code == 422, body

    path = f"{base}/{model['id']}"
    assert (await alice.patch(path, json={"enabled": True})).status_code == 409
    prices = {"input": "2", "output": "10", "cache_read": "0.2"}
    assert (await verify(alice, path, prices)).json()["pricing_status"] == "verified"
    etag = (await alice.get(path)).headers["etag"]
    stale = await alice.patch(path, json={"enabled": True}, headers={"If-Match": '"nope"'})
    assert stale.status_code == 412
    enabled = await alice.patch(path, json={"enabled": True}, headers={"If-Match": etag})
    assert enabled.status_code == 200, enabled.text

    # Roles: members read, only admins write.
    assert (await bob.get(path)).status_code == 200
    assert (await bob.patch(path, json={"priority": 5})).status_code == 403
    assert (await bob.post(base, json={**new_model, "model_id": "x"})).status_code == 403

    # TS-Q: another organization sees none of it.
    hidden = [
        await mallory.get(path),
        await mallory.patch(path, json={"priority": 1}),
        await verify(mallory, path, prices),
        await mallory.get(base),
        await mallory.post(base, json={**new_model, "model_id": "claude-sneaky"}),
        await mallory.get(f"/api/v1/orgs/{alice.org_id}/routing-policy"),
        await mallory.put(f"/api/v1/orgs/{alice.org_id}/routing-policy", json={"rules": {}}),
        await mallory.get(f"/api/v1/orgs/{alice.org_id}/routing-policy/versions"),
    ]
    assert [r.status_code for r in hidden] == [404] * len(hidden)
    assert "claude-sonnet-5" not in await models_by_id(mallory)
    alice_provider = await owner_sql(
        db_urls[1],
        "INSERT INTO model_providers (id, organization_id, kind, name) VALUES "
        "('00000000-0000-7000-8000-00000000c0de', :o, 'anthropic', 'Alpha key') RETURNING id",
        {"o": alice.org_id},
    )
    foreign = await mallory.post(
        f"/api/v1/orgs/{mallory.org_id}/models",
        json={**new_model, "provider_id": str(alice_provider[0][0]), "model_id": "z"},
    )
    assert foreign.status_code == 404


async def test_routing_policy_versions_validation_and_inheritance(
    users: Users, db_urls: tuple[str, str], system_url: str
) -> None:
    await seed(system_url)
    alice = await users.register("alice@routing.test", "Alpha")
    viewer = await users.register("val@routing.test")
    root = await users.register("root@routing.test", "Ops")
    await add_org_member(db_urls[1], alice.org_id, viewer.id, "viewer")
    await make_platform_admin(db_urls[1], root)
    policy = f"/api/v1/orgs/{alice.org_id}/routing-policy"

    current = await alice.get(policy)
    assert current.status_code == 200
    assert current.headers["etag"] == '"rp-v0"'
    body = current.json()
    assert body["scope"] == "platform"
    assert body["version"] == 0
    assert body["platform_version"] == 1
    # 30, the three calls of requirement and plan review, and the eleven task types of a
    # transformation dossier's sections (18 §4.2).
    assert len(body["effective"]["table"]) == 44
    assert body["effective"]["table"]["strategy"]["tier"] == "t3_reasoning"
    assert body["effective"]["table"]["design_architecture"]["tier"] == "t3_reasoning"

    async def put(rules: dict[str, Any], **headers: str) -> Any:
        return await alice.put(policy, json={"rules": rules}, headers=headers)

    unknown = await put({"tier_models": {"t2_balanced": "gpt-imaginary"}})
    assert unknown.status_code == 422
    assert unknown.json()["errors"][0]["loc"] == ["body", "rules", "tier_models", "t2_balanced"]
    assert (await put({"disabled_models": ["nope"]})).status_code == 422
    ineligible = await put({"tier_models": {"t1_light": "claude-opus-5-5"}})
    assert ineligible.json()["errors"][0]["type"] == "tier_ineligible"
    unverified = await put({"tier_models": {"t2_balanced": "claude-sonnet-5-5"}})
    assert unverified.json()["errors"][0]["type"] == "pricing_unverified"
    for bad in ({"task_overrides": {"teleport": {"tier": "t1_light"}}}, {"surprise": True}):
        assert (await put(bad)).status_code == 422

    saved = await put(
        {
            "max_effort": "high",
            "disabled_models": ["claude-fable-5-1"],
            "task_overrides": {"generate_docs": {"tier": "t1_light", "effort": "medium"}},
        },
        **{"If-Match": '"rp-v0"'},
    )
    assert saved.status_code == 200, saved.text
    assert saved.headers["etag"] == '"rp-v1"'
    effective = saved.json()["effective"]
    assert effective["max_effort"] == "high"
    assert effective["disabled_models"] == ["claude-fable-5-1"]
    assert effective["task_overrides"]["generate_docs"] == {
        "tier": "t1_light",
        "effort": "medium",
        "pinned": False,
    }
    assert effective["allowed_providers"] == ["anthropic", "openai", "gemini", "openai_compatible"]

    assert (await put({"max_effort": "low"}, **{"If-Match": '"rp-v0"'})).status_code == 412
    # Once the platform verifies Sonnet's pricing, it can be pinned for t2.
    sonnet = {m["model_id"]: m for m in (await root.get("/api/v1/admin/models")).json()["items"]}
    prices = {"input": "2", "output": "10", "cache_read": "0.2"}
    assert (
        await verify(root, f"/api/v1/admin/models/{sonnet['claude-sonnet-5-5']['id']}", prices)
    ).status_code == 200
    second = await put(
        {"tier_models": {"t2_balanced": "claude-sonnet-5-5"}}, **{"If-Match": '"rp-v1"'}
    )
    assert second.status_code == 200, second.text
    assert second.json()["version"] == 2
    assert second.json()["effective"]["max_effort"] == "max"  # a version replaces, not patches

    versions = (await alice.get(f"{policy}/versions")).json()["items"]
    assert [(v["version"], v["is_active"]) for v in versions] == [(2, True), (1, False)]
    assert (await viewer.get(policy)).status_code == 200
    assert (await viewer.put(policy, json={"rules": {}})).status_code == 403
    assert (await viewer.get(f"{policy}/versions")).status_code == 403

    # The platform default changes for everyone who has not overridden that part.
    platform = (await root.get("/api/v1/admin/routing-policy")).json()
    assert platform["seeded"] is True
    rules = platform["rules"]
    rules["table"]["generate_tests"]["tier"] = "t3_reasoning"
    updated = await root.put("/api/v1/admin/routing-policy", json=rules)
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"] == 2
    inherited = (await alice.get(policy)).json()["effective"]["table"]["generate_tests"]
    assert inherited["tier"] == "t3_reasoning"
    assert (await alice.put("/api/v1/admin/routing-policy", json=rules)).status_code == 403
    actions = await owner_sql(
        db_urls[1],
        "SELECT count(*) FROM audit_logs WHERE action = 'routing_policy.update'",
    )
    assert actions[0][0] == 3


async def test_ledger_grants_and_model_visibility(
    users: Users, db_urls: tuple[str, str], system_url: str
) -> None:
    """05 §4.6: cost_records is append-only for the app; token_usage is system-written."""
    await seed(system_url)
    alice = await users.register("alice@ledger.test", "Alpha")
    mallory = await users.register("mallory@ledger.test", "Mallet")
    platform_model = (await models_by_id(alice))["claude-haiku-5-5"]["id"]
    foreign_model = await owner_sql(
        db_urls[1],
        "INSERT INTO model_configurations (id, organization_id, provider_id, model_id, "
        "display_name, tier_eligibility, max_input_tokens, max_output_tokens, "
        "effort_levels_allowed) SELECT '00000000-0000-7000-8000-00000000f00d', :o, provider_id, "
        "'mallory-only', 'M', '{t1_light}', 1000, 100, '{low}' FROM model_configurations "
        "WHERE id = :m RETURNING id",
        {"o": mallory.org_id, "m": platform_model},
    )
    engine = create_async_engine(db_urls[0], pool_size=1, max_overflow=0)

    async def as_app(sql: str, params: dict[str, Any] | None = None) -> None:
        async with engine.connect() as conn, conn.begin():
            await conn.execute(
                text("SELECT set_config('app.org_id', :o, true)"), {"o": str(alice.org_id)}
            )
            await conn.execute(text(sql), params or {})

    usage = (
        "INSERT INTO model_usage (id, organization_id, model_config_id, provider, model, tier, "
        "status) VALUES (gen_random_uuid(), :o, :m, 'anthropic', 'x', 't1_light', 'success')"
    )
    try:
        await as_app(usage, {"o": alice.org_id, "m": platform_model})
        with pytest.raises(Exception, match="not visible"):
            await as_app(usage, {"o": alice.org_id, "m": foreign_model[0][0]})
        with pytest.raises(Exception, match="permission denied"):
            await as_app("DELETE FROM model_usage")
        with pytest.raises(Exception, match="permission denied"):
            await as_app(
                "INSERT INTO token_usage (id, organization_id, day, model_config_id, tier) "
                "VALUES (gen_random_uuid(), :o, current_date, :m, 't1_light')",
                {"o": alice.org_id, "m": platform_model},
            )
        await as_app(
            "INSERT INTO budgets (id, organization_id, scope_type, scope_id, limit_usd, policy) "
            "VALUES ('00000000-0000-7000-8000-0000000000bb', :o, 'organization', :o, 10, 'stop')",
            {"o": alice.org_id},
        )
        await as_app(
            "INSERT INTO cost_records (id, organization_id, budget_id, kind, amount_usd, "
            "expires_at) VALUES (gen_random_uuid(), :o, '00000000-0000-7000-8000-0000000000bb', "
            "'reservation', 0.5, now() + interval '15 minutes')",
            {"o": alice.org_id},
        )
        with pytest.raises(Exception, match="permission denied"):
            await as_app("UPDATE cost_records SET amount_usd = 0")
        with pytest.raises(Exception, match="permission denied"):
            await as_app("DELETE FROM budgets")
        with pytest.raises(Exception, match="check constraint"):
            await as_app(  # a reservation must expire; other kinds must not
                "INSERT INTO cost_records (id, organization_id, budget_id, kind, amount_usd) "
                "VALUES (gen_random_uuid(), :o, '00000000-0000-7000-8000-0000000000bb', "
                "'reservation', 1)",
                {"o": alice.org_id},
            )
    finally:
        await engine.dispose()


async def run_manage(system_url: str, *args: str) -> tuple[int, str]:
    env = {
        **os.environ,
        "AIFP_ENV": "local",
        "AIFP_DATABASE_SYSTEM_URL": system_url,
        "AIFP_LOG_LEVEL": "WARNING",
    }
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "aifp.manage",
        *args,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate()
    return process.returncode or 0, (out + err).decode()


async def test_manage_cli_seeds_and_grants_platform_admin(
    users: Users, db_urls: tuple[str, str], system_url: str
) -> None:
    code, output = await run_manage(system_url, "seed")
    assert code == 0, output
    assert '"routing_policy_created": true' in output
    ops = await users.register("ops@manage.test", "Ops")
    assert (await ops.get("/api/v1/admin/models")).status_code == 403

    code, output = await run_manage(system_url, "platform-admin", "OPS@manage.test")
    assert code == 0, output
    listed = await ops.get("/api/v1/admin/models")
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 4

    code, _ = await run_manage(system_url, "platform-admin", "ops@manage.test", "--revoke")
    assert code == 0
    assert (await ops.get("/api/v1/admin/models")).status_code == 403
    code, output = await run_manage(system_url, "platform-admin", "ghost@manage.test")
    assert code == 1
    assert "no active user" in output
    audit = await owner_sql(
        db_urls[1],
        "SELECT action, actor_type FROM audit_logs WHERE actor_type = 'system' ORDER BY id",
    )
    assert [tuple(row) for row in audit] == [
        ("registry.seed", "system"),
        ("user.platform_admin_grant", "system"),
        ("user.platform_admin_revoke", "system"),
    ]

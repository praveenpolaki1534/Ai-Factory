"""Key distribution rules (09 SC-14, 12 §8): the api seals only, the worker unseals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from aifp.core.sealing import generate_key_pair_pem
from aifp.core.settings import Environment, Settings
from aifp.main_api import create_app
from aifp.main_worker import UNSEAL_HANDLERS, build_worker, load_keyring


@pytest.fixture(scope="module")
def pems() -> tuple[tuple[str, str], tuple[str, str]]:
    return generate_key_pair_pem(), generate_key_pair_pem()


def _api_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": Environment.PRODUCTION,
        "database_url": SecretStr("postgresql+asyncpg://u:p@127.0.0.1:1/x"),
        "session_secret": SecretStr("s" * 48),
        "object_store_local_root": str(tmp_path),
    }
    values.update(overrides)
    return Settings(**values)


def test_api_refuses_a_private_key_outside_dev(
    tmp_path: Path, pems: tuple[tuple[str, str], tuple[str, str]]
) -> None:
    private, public = pems[0]
    settings = _api_settings(
        tmp_path, master_public_key=SecretStr(public), master_key=SecretStr(private)
    )
    with pytest.raises(RuntimeError, match="only the worker unseals"):
        create_app(settings)


def test_api_requires_the_public_key_outside_dev(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="AIFP_MASTER_PUBLIC_KEY"):
        create_app(_api_settings(tmp_path))


def test_api_rejects_a_weak_public_key(tmp_path: Path) -> None:
    _, weak_public = generate_key_pair_pem(bits=2048)
    with pytest.raises(RuntimeError, match="at least 3072"):
        create_app(_api_settings(tmp_path, master_public_key=SecretStr(weak_public)))


def test_api_seals_with_the_public_key(
    tmp_path: Path, pems: tuple[tuple[str, str], tuple[str, str]]
) -> None:
    app = create_app(_api_settings(tmp_path, master_public_key=SecretStr(pems[0][1])))
    assert app.state.sealer is not None
    assert app.state.sealer.kek_id == 1


def test_local_api_without_keys_starts_with_sealing_disabled(tmp_path: Path) -> None:
    app = create_app(_api_settings(tmp_path, env=Environment.LOCAL, cookie_secure=False))
    assert app.state.sealer is None


def test_worker_key_checks(pems: tuple[tuple[str, str], tuple[str, str]]) -> None:
    (private, public), (_, other_public) = pems
    assert load_keyring(Settings(env=Environment.LOCAL)) is None
    with pytest.raises(RuntimeError, match="required for the worker"):
        load_keyring(Settings(env=Environment.PRODUCTION))
    with pytest.raises(RuntimeError, match="does not belong"):
        load_keyring(
            Settings(master_key=SecretStr(private), master_public_key=SecretStr(other_public))
        )
    ring = load_keyring(
        Settings(master_key=SecretStr(private), master_public_key=SecretStr(public))
    )
    assert ring is not None
    assert ring.kek_ids == {1}
    with pytest.raises(RuntimeError, match="unusable"):
        load_keyring(Settings(master_key=SecretStr("garbage")))
    assert set(UNSEAL_HANDLERS) == {
        "credential_test",
        "classify_document",
        "task_execute",
        "run_plan",
        "run_triage",
        "extract_requirements",
        "propose_scope",
        "scope_feature_request",  # the scope analyst checks a person's feature
        "brand_logo_ideas",  # the logo designer calls a model
        "run_analyze",
        "check_contradictions",  # one call over requirement pairs worded differently
        "score_specification",  # one call scoring an approved specification
        "plugin_oauth_exchange",  # seals the token of a plugin MCP server's sign-in
    }


async def test_worker_builds_a_gateway_only_with_a_key_ring(
    pems: tuple[tuple[str, str], tuple[str, str]],
) -> None:
    """Model calls unseal provider keys, so only a worker holding the KEK gets a gateway."""
    (private, public), _ = pems
    url = SecretStr("postgresql+asyncpg://nobody:nothing@127.0.0.1:1/none")  # never connected
    base: dict[str, Any] = {"database_url": url, "database_system_url": url}
    keyed = Settings(**base, master_key=SecretStr(private), master_public_key=SecretStr(public))
    with_ring = build_worker(keyed, keyring=load_keyring(keyed))
    without = build_worker(Settings(**base), keyring=None)
    try:
        assert "llm_gateway" in with_ring.context.services
        assert {"credential_test", "classify_document", "task_execute"} <= set(with_ring.handlers)
        assert "llm_gateway" not in without.context.services
        assert not {"credential_test", "classify_document"} & set(without.handlers)
    finally:
        for worker in (with_ring, without):
            await worker.system_sessions.kw["bind"].dispose()
            await worker.context.app_sessions.kw["bind"].dispose()

from __future__ import annotations

import httpx
import pytest
from pydantic import ValidationError

from sandbox_runner import __version__
from sandbox_runner.app import create_app
from sandbox_runner.settings import Environment, SandboxRuntime, Settings


async def test_healthz_reports_runtime() -> None:
    app = create_app(Settings(env=Environment.LOCAL, sandbox_runtime=SandboxRuntime.RUNC))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://runner") as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "status": "ok",
        "service": "sandbox-runner",
        "version": __version__,
        "runtime": "runc",
        # Admission: nothing live, the default capacity (no engine memory read yet), no line.
        "sandboxes": 0,
        "capacity": 10,
        "waiting": 0,
        "oldest_wait_s": 0.0,
    }


async def test_no_public_docs_or_schema() -> None:
    transport = httpx.ASGITransport(app=create_app(Settings()))
    async with httpx.AsyncClient(transport=transport, base_url="http://runner") as client:
        for path in ("/docs", "/openapi.json", "/redoc"):
            assert (await client.get(path)).status_code == 404


def test_defaults_to_gvisor() -> None:
    assert Settings().sandbox_runtime is SandboxRuntime.RUNSC


@pytest.mark.parametrize("env", [Environment.LOCAL, Environment.CI])
def test_runc_allowed_in_dev(env: Environment) -> None:
    assert Settings(env=env, sandbox_runtime=SandboxRuntime.RUNC).sandbox_runtime == "runc"


@pytest.mark.parametrize("env", [Environment.STAGING, Environment.PRODUCTION])
def test_runc_refused_outside_dev(env: Environment) -> None:
    with pytest.raises(ValidationError, match="runc is not allowed"):
        Settings(env=env, sandbox_runtime=SandboxRuntime.RUNC)


def test_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIFP_ENV", "production")
    monkeypatch.setenv("AIFP_SANDBOX_RUNTIME", "runsc")
    assert Settings().env is Environment.PRODUCTION

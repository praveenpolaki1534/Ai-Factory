from __future__ import annotations

from aifp import __version__
from aifp.core.readiness import CheckResult, ReadinessCheck
from aifp.core.settings import Settings
from aifp.main_api import create_app
from tests.helpers import make_client


def _check(result: CheckResult) -> ReadinessCheck:
    async def check() -> CheckResult:
        return result

    return check


def _raising_check(exc: Exception) -> ReadinessCheck:
    async def check() -> CheckResult:
        raise exc

    return check


async def test_healthz_reports_liveness(unit_settings: Settings) -> None:
    async with make_client(create_app(unit_settings, readiness_checks={})) as client:
        response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "api", "version": __version__}
    assert response.headers["cache-control"] == "no-store"


async def test_readyz_ready_when_all_checks_pass(unit_settings: Settings) -> None:
    checks = {"database": _check(CheckResult(ok=True)), "migrations": _check(CheckResult(ok=True))}
    async with make_client(create_app(unit_settings, readiness_checks=checks)) as client:
        response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {
            "database": {"status": "ok", "detail": None},
            "migrations": {"status": "ok", "detail": None},
        },
    }


async def test_readyz_503_lists_failing_check(unit_settings: Settings) -> None:
    checks = {
        "database": _check(CheckResult(ok=True)),
        "migrations": _check(CheckResult(ok=False, detail="schema not migrated")),
    }
    async with make_client(create_app(unit_settings, readiness_checks=checks)) as client:
        response = await client.get("/readyz")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["migrations"] == {"status": "fail", "detail": "schema not migrated"}
    assert body["checks"]["database"]["status"] == "ok"


async def test_readyz_hides_exception_details(unit_settings: Settings) -> None:
    secret_message = "password authentication failed for user aifp_app at 10.0.1.10"
    checks = {"database": _raising_check(OSError(secret_message))}
    async with make_client(create_app(unit_settings, readiness_checks=checks)) as client:
        response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json()["checks"]["database"] == {"status": "fail", "detail": "unavailable"}
    assert secret_message not in response.text


async def test_readyz_unreachable_database_fails_closed(unit_settings: Settings) -> None:
    """Real checks against a closed port: must report not_ready, never raise."""
    app = create_app(unit_settings)
    try:
        async with make_client(app) as client:
            response = await client.get("/readyz")
    finally:
        await app.state.engine.dispose()

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["database"]["status"] == "fail"

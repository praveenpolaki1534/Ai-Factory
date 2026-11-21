"""An install that could not reach its registry is infrastructure, not a failure of the code.

A minute without internet made pip answer "No matching distribution found" (the egress proxy
said 503 to every attempt); the install counted as failed, its attempts ran out and the whole
migration run stopped with every remaining task blocked.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from aifp.gates.runner import GateRunner, _network_trouble
from aifp.sandbox.service import SandboxRef

PIP_PROXY_503 = "\n".join([
    "Requirement already satisfied: sqlalchemy<3,>=2.0 in /usr/local/lib/python3.12 (2.1.8)",
    "WARNING: Retrying (Retry(total=0, connect=None, read=None, redirect=None, status=None)) after"
    " connection broken by 'ProxyError('Cannot connect to proxy.', OSError('Tunnel connection"
    " failed: 503 Service Unavailable'))': /simple/email-validator/",
    "ERROR: Could not find a version that satisfies the requirement email-validator<3,>=2.1"
    " (from versions: none)",
    "ERROR: No matching distribution found for email-validator<3,>=2.1",
])  # fmt: skip
NPM_DNS = "\n".join([
    "npm ERR! code ENOTFOUND",
    "npm ERR! syscall getaddrinfo",
    "npm ERR! network request to https://registry.npmjs.org/vite failed, reason: getaddrinfo"
    " ENOTFOUND registry.npmjs.org",
])  # fmt: skip
COMPOSER_DENIED = (
    "    Failed to download doctrine/inflector from dist: curl error 56 while downloading"
    " https://api.github.com/repos/doctrine/inflector/zipball/46351b6: CONNECT tunnel failed,"
    " response 403"
)
PIP_MISSING = "\n".join([
    "ERROR: Could not find a version that satisfies the requirement fastapi-imaginary==9.9"
    " (from versions: none)",
    "ERROR: No matching distribution found for fastapi-imaginary==9.9",
])  # fmt: skip


def test_registry_trouble_is_recognised_for_pip_and_npm() -> None:
    assert "503 Service Unavailable" in (_network_trouble(PIP_PROXY_503) or "")
    assert "ENOTFOUND" in (_network_trouble(NPM_DNS) or "")


def test_a_refusal_or_a_missing_package_is_not_network_trouble() -> None:
    assert _network_trouble(COMPOSER_DENIED) is None  # the allowlist: asking again is refused
    assert _network_trouble(PIP_MISSING) is None  # the package does not exist: the code's fault


class OneCommand:
    """The sandbox service's exec, answering one finished command."""

    def __init__(self, exit_code: int, output: str) -> None:
        self.result = SimpleNamespace(
            status="exited", exit_code=exit_code, output_tail=output, duration_ms=5
        )

    async def exec(self, ref: SandboxRef, argv: list[str], **_: Any) -> tuple[UUID, Any]:
        return uuid4(), self.result


async def _install(tmp_path: Path, output: str, *, egress: str | None) -> Any:
    runner = GateRunner(None, OneCommand(1, output))  # type: ignore[arg-type]
    ref = SandboxRef(uuid4(), uuid4(), uuid4(), None, None, tmp_path)
    return await runner._command("install", ref, ["pip", "install"], "task", egress=egress)


async def test_an_install_the_network_stopped_is_an_infrastructure_error(tmp_path: Path) -> None:
    outcome = await _install(tmp_path, PIP_PROXY_503, egress="pypi")
    assert outcome.status == "error"  # asked again after a wait; the task's attempt is kept
    assert outcome.reason.startswith("network trouble: WARNING: Retrying")
    assert outcome.blockers[0]["summary"].startswith("ERROR: No matching distribution")


async def test_a_real_install_failure_still_fails(tmp_path: Path) -> None:
    assert (await _install(tmp_path, PIP_MISSING, egress="pypi")).status == "fail"
    assert (await _install(tmp_path, COMPOSER_DENIED, egress="composer")).status == "fail"
    # A command without egress never downloads: its output is the code's, whatever it says.
    assert (await _install(tmp_path, NPM_DNS, egress=None)).status == "fail"

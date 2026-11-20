"""The accessibility and performance audit's companion (sandbox_runner.audit) without Docker: the
vendored axe-core reaches the workspace through the sandbox before the companion starts, the
companion is hardened like the others and runs the runner's own script, and the request is
validated."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from sandbox_runner.audit import AUDIT_SCRIPT, AXE_FILE, axe_source
from sandbox_runner.engine import Completed
from tests.test_runner import FakeEngine, Runner, spec


class StdinEngine(FakeEngine):
    """Keeps what each exec was given on its standard input."""

    def __init__(self) -> None:
        super().__init__()
        self.stdin: list[bytes | None] = []
        self.write_fails = False

    async def exec(
        self,
        name: str,
        argv: list[str],
        *,
        workdir: str,
        env: dict[str, str],
        stdin: bytes | None = None,
        timeout_s: float,
        detach: bool = False,
    ) -> Completed:
        self.stdin.append(stdin)
        if self.write_fails and stdin is not None:
            return Completed(1, b"", b"sh: read-only file system", 0, 26, False)
        return await super().exec(
            name, argv, workdir=workdir, env=env, stdin=stdin, timeout_s=timeout_s, detach=detach
        )


def test_the_vendored_axe_core_keeps_its_licence_header() -> None:
    source = axe_source()
    head = source[:600].decode("utf-8")
    assert head.startswith("/*! axe v4.")
    assert "Mozilla Public" in head
    assert "http://mozilla.org/MPL/2.0/" in head
    assert "This entire copyright notice must appear in every copy" in head
    assert len(source) > 400_000  # the whole build, not a stub


async def test_axe_is_written_through_the_sandbox_and_the_companion_audits_offline() -> None:
    engine = StdinEngine()
    client = Runner(engine)
    created = spec(image="python312")
    sandbox_id = created["sandbox_id"]
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    audit_id = str(uuid4())
    body: dict[str, Any] = {
        "audit_id": audit_id,
        "port": 8123,
        "out_dir": ".aifp-audit-1",
        "admin_email": "admin@example.test",
        "admin_password": "Secret-1",
        "timeout_s": 300,
    }
    answer = await client.call("POST", f"/v1/sandboxes/{sandbox_id}/audit", body)
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "audit_id": audit_id, "exit_code": 0, "timed_out": False, "output_tail": "done\n",
    }  # fmt: skip
    # axe-core went into the out folder through the sandbox, before the companion started.
    name, argv, workdir, _env, _detach = engine.execs[-1]
    assert name == f"aifp-sbx-{sandbox_id}"
    assert argv == ["sh", "-c", 'cat > "$1"', "aifp", f".aifp-audit-1/{AXE_FILE}"]
    assert workdir == "/workspace"
    assert engine.stdin[-1] == axe_source()
    [(args, timeout_s)] = engine.once
    assert timeout_s == 300
    assert args[:4] == ["run", "--rm", "--name", f"aifp-audit-{audit_id}"]
    assert args[args.index("--network") + 1] == f"container:aifp-sbx-{sandbox_id}"
    for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"):
        assert flag in args
    assert "AIFP_AUDIT_ADMIN_EMAIL=admin@example.test" in args
    image = args.index("aifp/sbx-playwright:latest")
    assert args[image + 1 : image + 4] == ["python3", "-c", AUDIT_SCRIPT]
    port, out, options = args[image + 4 :]
    assert (port, out) == ("8123", ".aifp-audit-1")
    assert json.loads(options) == {"pages": [], "max_pages": 10, "login_path": "/login"}


async def test_no_companion_starts_when_axe_cannot_be_written() -> None:
    engine = StdinEngine()
    engine.write_fails = True
    client = Runner(engine)
    created = spec()
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    body = {"audit_id": str(uuid4()), "port": 8123, "out_dir": ".aifp-audit-2"}
    answer = await client.call("POST", f"/v1/sandboxes/{created['sandbox_id']}/audit", body)
    assert answer.status_code == 200
    assert answer.json()["exit_code"] == 1
    assert "axe-core could not be written" in answer.json()["output_tail"]
    assert engine.once == []


async def test_the_audit_request_is_validated() -> None:
    engine = StdinEngine()
    client = Runner(engine)
    created = spec()
    assert (await client.call("POST", "/v1/sandboxes", created)).status_code == 201
    path = f"/v1/sandboxes/{created['sandbox_id']}/audit"
    body = {"audit_id": str(uuid4()), "port": 8123, "out_dir": ".aifp-audit-3"}
    for bad in (
        {**body, "out_dir": "../../etc"},
        {**body, "pages": ["javascript:alert(1)"]},
        {**body, "pages": ["/a b"]},
        {**body, "pages": ["/"] * 21},
        {**body, "max_pages": 0},
        {**body, "login_path": "http://elsewhere/login"},
        {**body, "port": 22},
    ):
        assert (await client.call("POST", path, bad)).status_code == 422, bad
    assert (await client.call("POST", f"/v1/sandboxes/{uuid4()}/audit", body)).status_code == 404

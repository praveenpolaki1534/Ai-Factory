"""``exec.*`` tools through the real runtime and ToolGateway (04 §8.4, 08 §C7, §C12, 09 SC-39).

The development machine has no container runner, so the isolated path runs on a test double: the
local process backend *declared* isolated, driven only by the scripted commands below. The real
local backend is not isolated, and the first test shows agents never see ``exec.*`` there.
No real model is called.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aifp.agents.runtime import Outcome
from aifp.core.objectstore import LocalObjectStore
from aifp.llm.types import LLMRequest
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    ToolTurn,
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)

# ~33 KB of output and exit code 3: enough to need head/tail clipping and exec.logs.
# Bytes with LF endings, so the sizes hold on every platform (print would write CRLF on Windows).
LOUD = (
    "import sys\n\n"
    "for i in range(3000):\n"
    "    sys.stdout.buffer.write(f'line {i:05d}\\n'.encode())\n"
    "sys.stdout.flush()\n"
    "sys.exit(3)\n"
)
REPORT = ("task.report", {"status": "completed", "summary": "Ran it.", "changed_files": []})


class IsolatedForTests(LocalProcessSandbox):
    host = "test-isolated"
    isolated = True


async def results(w: World) -> list[tuple[str, bool, dict[str, Any]]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT tool_name, is_error, content FROM agent_messages WHERE type = 'tool_result' "
        "ORDER BY seq",
    )
    return [(r[0], r[1], json.loads(r[2]) if isinstance(r[2], str) else r[2]) for r in rows]


def last_exec_ref(req: LLMRequest) -> str:
    for block in reversed(req.messages[-1].content):
        if block.type == "tool_result" and block.text and "exec_ref" in block.text:
            return str(json.loads(block.text)["exec_ref"])
    msg = "no exec_ref in the last tool results"
    raise AssertionError(msg)


async def test_exec_tools_are_not_offered_without_isolation(world: World) -> None:  # noqa: F811
    w = world
    w.executor.runtime.sandboxes = SandboxService(w.sessions, LocalProcessSandbox())
    await plan(w, task("items"))
    w.provider.turns = [[("exec.run", {"argv": ["python", "-V"]})], [REPORT]]
    assert await w.execute("items") is Outcome.REPORTED
    offered = {t.name for t in w.provider.requests[0].tools or ()}
    assert {"fs.read", "context.get_spec"} <= offered
    assert not offered & {"exec.run", "exec.logs"}  # not even described to the model
    [(name, is_error, content)] = [c for c in await results(w) if c[0] != "task.report"]
    assert (name, is_error, content["error"]) == ("exec.run", True, "permission_denied")
    count = await owner_sql(w.owner_url, "SELECT count(*) FROM sandbox_execs")
    assert count[0][0] == 0


@pytest.fixture
def objects() -> Iterator[LocalObjectStore]:
    root = Path(tempfile.mkdtemp(prefix="aifp-obj-"))
    try:
        yield LocalObjectStore(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


async def test_exec_run_and_logs_on_an_isolated_sandbox(
    world: World,  # noqa: F811
    objects: LocalObjectStore,
) -> None:
    w = world
    w.executor.runtime.sandboxes = SandboxService(w.sessions, IsolatedForTests())
    w.executor.runtime.object_store = objects
    await plan(w, task("items"))

    def page(req: LLMRequest) -> ToolTurn:
        ref = last_exec_ref(req)
        return [("exec.logs", {"exec_ref": ref, "offset": 4096, "length": 22})]

    w.provider.turns = [
        [("fs.write_new", {"path": "app/loud.py", "content": LOUD})],
        [("exec.run", {"argv": ["python", "app/loud.py"]})],
        page,
        [
            ("exec.run", {"argv": ["python", "-c", "print(1)"]}),
            ("exec.run", {"argv": ["git", "status"]}),
            ("exec.run", {"argv": ["python", "loud.py"], "cwd": "../outside"}),
        ],
        [
            (
                "task.report",
                {"status": "completed", "summary": "Ran it.", "changed_files": ["app/loud.py"]},
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    assert {"exec.run", "exec.logs"} <= {t.name for t in w.provider.requests[0].tools or ()}
    calls = await results(w)

    _, is_error, ran = calls[1]
    assert not is_error
    assert (ran["status"], ran["exit_code"], ran["archived"]) == ("exited", 3, True)
    assert ran["output_bytes"] == 3000 * len("line 00000\n")
    assert ran["output"].startswith("line 00000\n")
    assert "[truncated: " in ran["output"]
    assert ran["output"].endswith("line 02999\n")

    _, is_error, logs = calls[2]
    assert not is_error
    expected = "".join(f"line {i:05d}\n" for i in range(3000)).encode()[4096 : 4096 + 22]
    assert logs["content"] == expected.decode()  # the bytes the head/tail result left out
    assert (logs["total_bytes"], logs["next_offset"]) == (ran["output_bytes"], 4096 + 22)

    denied = [(c[0], c[2].get("error"), c[2].get("message", "")) for c in calls[3:6]]
    assert denied[0][:2] == ("exec.run", "command_denied")
    assert "inline code" in denied[0][2]
    assert denied[1][:2] == ("exec.run", "command_denied")
    assert "git is not an allowed command" in denied[1][2]
    assert denied[2][:2] == ("exec.run", "path_denied")

    [row] = await owner_sql(
        w.owner_url,
        "SELECT origin, argv, exit_code, log_ref IS NOT NULL, agent_execution_id IS NOT NULL "
        "FROM sandbox_execs",
    )
    assert tuple(row) == ("agent_tool", ["python", "app/loud.py"], 3, True, True)
    [sandbox] = await owner_sql(
        w.owner_url, "SELECT kind, runner_host, status FROM sandbox_environments"
    )
    assert tuple(sandbox) == ("task", "test-isolated", "destroyed")  # closed with the attempt


class IsolatedWithDatabase(IsolatedForTests):
    def __init__(self) -> None:
        self.asked = 0
        self.images: list[str | None] = []

    async def database(self, workdir: Path, image: str | None = None) -> str | None:
        self.asked += 1
        self.images.append(image)
        return f"postgresql://app:pw@db:5432/d_{self.asked}"


async def test_exec_run_gets_the_attempts_database(world: World) -> None:  # noqa: F811
    w = world
    client = IsolatedWithDatabase()
    w.executor.runtime.sandboxes = SandboxService(w.sessions, client)
    await plan(w, task("items"))
    script = "import os\n\nprint(os.environ.get('DATABASE_URL'))\n"
    show = ["python", "app/show.py"]
    w.provider.turns = [
        [("fs.write_new", {"path": "app/show.py", "content": script})],
        [("exec.run", {"argv": show})],  # no stack yet: no database
        [("fs.write_new", {"path": "app/main.py", "content": "X = 1\n"})],
        [("exec.run", {"argv": show}), ("exec.run", {"argv": show})],
        [
            (
                "task.report",
                {
                    "status": "completed",
                    "summary": "Ran it.",
                    "changed_files": ["app/main.py", "app/show.py"],
                },
            )
        ],
    ]
    assert await w.execute("items") is Outcome.REPORTED
    outputs = [c[2]["output"].strip() for c in await results(w) if c[0] == "exec.run"]
    assert outputs == [
        "None",
        "postgresql+psycopg://app:pw@db:5432/d_1",
        "postgresql+psycopg://app:pw@db:5432/d_1",  # one database for the whole attempt
    ]
    assert client.asked == 1
    # On the network of the image the backend's commands run in (php83 for Laravel, say).
    assert client.images == ["python312"]

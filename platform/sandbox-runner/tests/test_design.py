"""The design companion (sandbox_runner.design) without Docker or a browser: the request is
validated (a Figma file key, a node id, a link's name), the companion is hardened like the others
but sits on the egress network alone, reaches Figma through the proxy's design port only, and
its one-line answer is read back. The script against a real prototype is run by hand (a public
file through the live proxy)."""

from __future__ import annotations

import json
import time
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from sandbox_runner.design import DESIGN_SCRIPT, MARKER, DesignRequest, parse
from sandbox_runner.engine import Completed
from tests.test_runner import FakeEngine, Runner, settings


def body(**changes: Any) -> dict[str, Any]:
    return {
        "view_id": str(uuid4()),
        "file_key": "o6e1u3ZRyhIux9g2jrt0aK",
        "mode": "frame",
        "node_id": "40:457",
        "follow": "Continue with this product",
        "timeout_s": 150,
        **changes,
    }


class AnsweringEngine(FakeEngine):
    """A companion that printed its answer after some noise."""

    async def run_once(self, args: list[str], timeout_s: float) -> Completed:
        self.once.append((args, timeout_s))
        answer = {"ok": True, "node_id": "40-893", "name": "V3 · Step 2 · Content"}
        out = ("noise\n" + MARKER + json.dumps(answer) + "\n").encode()
        return Completed(0, out, b"", len(out), 0, False)


async def test_the_companion_opens_figma_through_the_proxys_design_port_only() -> None:
    engine = AnsweringEngine()
    client = Runner(engine, settings(egress_network="aifp-egress"))
    request = body()
    answer = await client.call("POST", "/v1/designs/view", request)
    assert answer.status_code == 200, answer.text
    assert answer.json()["answer"] == {
        "ok": True,
        "node_id": "40-893",
        "name": "V3 · Step 2 · Content",
    }
    [(args, timeout_s)] = engine.once
    assert timeout_s == 150
    assert args[:4] == ["run", "--rm", "--name", f"aifp-design-{request['view_id']}"]
    assert args[args.index("--network") + 1] == "aifp-egress"
    for flag in ("--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges:true"):
        assert flag in args
    assert "--mount" not in args  # no workspace, no sandbox: nothing of a project is reachable
    assert "aifp.kind=design" in args
    expires = int(next(a for a in args if a.startswith("aifp.expires_at=")).split("=", 1)[1])
    assert time.time() + 150 < expires <= time.time() + 150 + 61
    image = args.index("aifp/sbx-playwright:latest")
    assert args[image + 1 : image + 4] == ["python3", "-c", DESIGN_SCRIPT]
    options = json.loads(args[image + 4])
    assert options == {
        "file_key": "o6e1u3ZRyhIux9g2jrt0aK",
        "mode": "frame",
        "node_id": "40-457",
        "follow": "Continue with this product",
        "max_frames": 40,
        "budget_s": 125,
        "proxy": "http://egress-proxy:3130",
    }


async def test_a_runner_without_an_egress_network_opens_no_design() -> None:
    engine = AnsweringEngine()
    client = Runner(engine)
    answer = await client.call("POST", "/v1/designs/view", body())
    assert answer.status_code == 409
    assert engine.once == []


@pytest.mark.parametrize(
    "changes",
    [
        {"file_key": "../etc"},
        {"file_key": "short"},
        {"node_id": "41:1977; rm"},
        {"follow": ""},
        {"follow": "x" * 121},
        {"mode": "edit"},
        {"max_frames": 61},
        {"timeout_s": 5},
    ],
)
def test_only_a_figma_file_a_node_and_a_links_name_are_accepted(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DesignRequest.model_validate(body(**changes))


def test_the_answer_is_the_last_marked_line() -> None:
    first = MARKER + json.dumps({"ok": False})
    last = MARKER + json.dumps({"ok": True, "frames": []})
    assert parse(f"{first}\nlog line\n{last}\n".encode()) == {"ok": True, "frames": []}
    assert parse(b"no answer at all\n") is None
    assert parse((MARKER + "{broken").encode()) is None


def test_the_script_compiles() -> None:
    compile(DESIGN_SCRIPT, "design_script", "exec")

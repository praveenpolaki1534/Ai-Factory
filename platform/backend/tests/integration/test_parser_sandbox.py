"""Documents parsed in the parser sandbox (09 SC-26 [P8]; P10 slice 15).

A real sandbox-runner on a real Docker engine runs ``aifp.documents.binary`` in the
``aifp/parser`` image (no network, a read-only root, never root). A PDF, a DOCX and an XLSX come
back as exactly the chunks the child-process parser gives; damaged and password-protected files
are refused the same way; each parse leaves no directory in the workspace and no container on
the engine.

Skipped without Docker, the parser and PostgreSQL images or the runner's virtualenv::

    docker build -f platform/sandbox-images/parser/Dockerfile -t aifp/parser:latest platform/backend
    (cd platform/sandbox-runner && uv sync)
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest

from aifp.documents.binary import DOCX, PDF, XLSX, BinaryExtractError, extract_isolated
from aifp.sandbox.parser import SandboxedParser
from aifp.sandbox.runner import RunnerSandbox
from tests.integration.test_gates_on_runner import (
    SECRET,
    _project_containers,
    _ready,
    _runner_process,
)
from tests.unit.test_binary_extract import docx_bytes, pdf_bytes, xlsx_bytes

pytestmark = pytest.mark.docker
PARSER_IMAGE = "aifp/parser:latest"


@pytest.fixture
def parser_runner(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    docker = _ready()
    if (
        docker is None
        or subprocess.run(
            [docker, "image", "inspect", PARSER_IMAGE], capture_output=True, check=False
        ).returncode
    ):
        pytest.skip(f"needs Docker, {PARSER_IMAGE}, PostgreSQL and the runner's virtualenv")
    root = tmp_path / "workspaces"
    root.mkdir()
    with _runner_process(root, None) as url:
        yield url, root


def chunks(extracted: object) -> list[tuple[object, ...]]:
    return [
        (c.kind, c.content, c.heading_path, c.page, c.metadata)
        for c in extracted.chunks  # type: ignore[attr-defined]
    ]


async def test_documents_are_parsed_in_the_parser_sandbox(
    parser_runner: tuple[str, Path],
) -> None:
    url, root = parser_runner
    org, project = uuid4(), uuid4()
    client = RunnerSandbox(url, key_id="worker", secret=SECRET, workspace_root=root)
    parser = SandboxedParser(client, root)
    where = {"runner": parser, "org_id": org, "project_id": project}
    try:
        for media, data in (
            (PDF, pdf_bytes(["Sell things online.", "Second page text."])),
            (DOCX, docx_bytes()),
            (XLSX, xlsx_bytes()),
        ):
            sandboxed = await extract_isolated(media, data, **where)  # type: ignore[arg-type]
            local = await extract_isolated(media, data)
            assert chunks(sandboxed) == chunks(local), media
            assert sandboxed.chunks
            assert (sandboxed.page_count, sandboxed.char_count) == (
                local.page_count, local.char_count
            )  # fmt: skip

        # Refused as the child process refuses them.
        for media, data, code in (
            (PDF, b"%PDF-1.7 garbage", "corrupt"),
            (XLSX, b"nope", "corrupt"),
            (PDF, pdf_bytes(["secret"], password="pw"), "encrypted"),
        ):
            with pytest.raises(BinaryExtractError) as refused:
                await extract_isolated(media, data, **where)  # type: ignore[arg-type]
            assert refused.value.code == code

        # Nothing stays: no parse directory, no container.
        assert not list((root / str(org) / str(project) / "_parse").glob("*"))
        assert _project_containers(project) == []
    finally:
        await client.aclose()

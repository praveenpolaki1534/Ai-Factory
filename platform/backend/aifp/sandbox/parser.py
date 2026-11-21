"""The parser sandbox (09 SC-26 [P8]; P10 slice 15).

With ``AIFP_DOCUMENT_PARSER=sandbox`` the worker never parses PDF, DOCX or XLSX itself, not even
in a child process: :class:`SandboxedParser` runs :mod:`aifp.documents.binary` in the
``aifp/parser`` image (``platform/sandbox-images/parser``) through the sandbox-runner, with
SC-28's flags (no network, a read-only root, no capabilities, never root, CPU, memory and PID
limits).

For each document:

1. the bytes are written to a directory of their own in the project's workspace
   (``<org>/<project>/_parse/<id>/input.bin``), the only thing the sandbox mounts;
2. ``python -I -m aifp.documents.binary <kind> --in input.bin --out result.json`` runs there
   with the extraction's time limit; the answer is a file, because the runner keeps at most
   1 MiB of a command's output and an extraction may be 8 MB;
3. the answer is read back, the sandbox released and the directory removed, whatever happened.

A command that ran out of time is ``extraction_timeout``; one that ended without an answer
(killed by its memory limit, a crash) is ``extraction_failed``. A runner that cannot be reached
raises :class:`~aifp.sandbox.client.SandboxUnavailableError`: the ingest job is retried later.
"""

from __future__ import annotations

import asyncio
import contextlib
import shutil
from pathlib import Path
from uuid import UUID

from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.documents.binary import BinaryExtractError
from aifp.sandbox.client import SandboxClient

log = get_logger(__name__)

PARSER_IMAGE = "parser"  # the runner's image key for aifp/parser
INPUT, OUTPUT = "input.bin", "result.json"
MAX_ANSWER_BYTES = 64 * 1024 * 1024


class SandboxedParser:
    def __init__(self, client: SandboxClient, workspace_root: Path) -> None:
        self.client = client
        self.workspace_root = workspace_root

    def _prepare(self, workdir: Path, data: bytes) -> None:
        workdir.mkdir(parents=True)
        (workdir / INPUT).write_bytes(data)

    def _answer(self, workdir: Path) -> bytes | None:
        path = workdir / OUTPUT
        if not path.is_file() or path.stat().st_size > MAX_ANSWER_BYTES:
            return None
        return path.read_bytes()

    async def run(
        self, kind: str, data: bytes, *, org_id: UUID, project_id: UUID, timeout_s: float
    ) -> bytes:
        workdir = self.workspace_root / str(org_id) / str(project_id) / "_parse" / uuid7().hex
        await asyncio.to_thread(self._prepare, workdir, data)
        try:
            result = await self.client.exec(
                workdir,
                ["python", "-I", "-m", "aifp.documents.binary", kind,
                 "--in", INPUT, "--out", OUTPUT],
                timeout_s=int(timeout_s),
                image=PARSER_IMAGE,
            )  # fmt: skip
            if result.status == "timed_out":
                raise BinaryExtractError(
                    "extraction_timeout", f"extraction took longer than {int(timeout_s)} s"
                )
            answer = await asyncio.to_thread(self._answer, workdir)
            if result.exit_code != 0 or not answer:
                log.warning(
                    "document.parser_sandbox_failed", kind=kind, status=result.status,
                    exit_code=result.exit_code,
                )  # fmt: skip
                raise BinaryExtractError("extraction_failed", "the extractor ended unexpectedly")
            return answer
        finally:
            with contextlib.suppress(Exception):
                await self.client.release(workdir)
            await asyncio.to_thread(shutil.rmtree, workdir, True)

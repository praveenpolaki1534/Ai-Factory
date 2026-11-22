"""``exec.run`` and ``exec.logs`` (04 §8.4, 08 §C7, 09 SC-39).

Offered only when the attempt has an **isolated** sandbox (08 §C12): the agent runtime leaves them
out of the tool list on the local development backend, so the model never sees them there.

- ``exec.run`` checks the command policy (:mod:`aifp.sandbox.policy`, argv[0] against the stack
  adapter's allowlist), opens the attempt's sandbox on first use, runs the command with a
  ``sandbox_execs`` evidence row (origin ``agent_tool``), archives the full output to the object
  store (``log_ref``) and returns the exit metadata with the head 4 KiB and tail 12 KiB of output.
- Once a stack is detected and the backend has a database service, every command gets the
  attempt's own empty PostgreSQL database in the stack's environment (``DATABASE_URL``).
- ``exec.logs`` pages through that archive by byte range; commands of other projects are not
  visible (the row must belong to this project, and RLS scopes it to the tenant).
- **Before an install** (gap analysis G-20) the stack's npm and pip manifests are read against
  what they were at the attempt's base (:func:`aifp.adapters.manifests.refused_sources`): an
  entry the attempt added that names a URL, a git reference, a local path or another index is
  not installed. The install does not run, and the command's result says which entries and
  why (``dependency_install_failed``, status ``refused``). After an install that ran, the
  packages the manifests name that the base did not are stored on the install's evidence row
  (``sandbox_execs.reports``: ``{"kind": "new_dependencies", "packages": [...]}``).
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import text

from aifp.adapters import ADAPTERS, Stack, detect, exec_commands, frontend, manifests
from aifp.adapters.base import uses_database_service
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import ObjectStore, project_key
from aifp.sandbox.client import ExecResult, SandboxUnavailableError
from aifp.sandbox.policy import CommandDeniedError, check
from aifp.sandbox.runner import SandboxLostError
from aifp.sandbox.service import SandboxRef, SandboxService
from aifp.workspace.files import FileOpError

HEAD_BYTES = 4 * 1024
TAIL_BYTES = 12 * 1024
INSTALL_TIMEOUT_S = 1200
# The files a stack's dependencies are installed from: a change to one means a new install.
MANIFESTS = ("requirements.txt", "pyproject.toml", "package.json", "package-lock.json")
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
# A work-directory path -> the file's text at the attempt's base, or None when it was not there.
BaseText = Callable[[str], Awaitable[str | None]]


class BrowserRun(Protocol):
    """Runs the work directory's end-to-end tests in ``ref`` as the ``e2e_tests`` gate does
    (:meth:`aifp.gates.runner.GateRunner.e2e_for_tool`, injected by the agent runtime: the tool
    layer does not import the gates). Returns plain data, :func:`aifp.tools.e2e_tools.summarize`
    reads it."""

    async def __call__(
        self,
        ref: SandboxRef,
        *,
        files: list[str],
        tests: list[str],
        timeout_s: int,
        agent_execution_id: UUID | None,
    ) -> dict[str, Any]: ...


class BrowserLook(Protocol):
    """Opens the work directory's application in a browser in ``ref`` and carries out ``steps``
    (:meth:`aifp.gates.runner.GateRunner.browser_for_tool`, injected like :class:`BrowserRun`).
    Returns plain data, :func:`aifp.tools.browser_tools.summarize` reads it."""

    async def __call__(
        self,
        ref: SandboxRef,
        *,
        steps: list[dict[str, Any]],
        viewport: str,
        sign_in: bool,
        timeout_s: int,
        agent_execution_id: UUID | None,
    ) -> dict[str, Any]: ...


@dataclass
class ExecAccess:
    """One attempt's sandbox, opened lazily on the first command and closed with the attempt.
    ``e2e`` runs the end-to-end tests in it (``e2e.run``) and ``browser`` opens the application
    in a browser (``browser.check``); None where the runtime has none."""

    sandboxes: SandboxService
    store: ObjectStore | None
    organization_id: UUID
    project_id: UUID
    run_id: UUID | None
    task_id: UUID | None
    agent_execution_id: UUID | None
    workdir: Path
    ref: SandboxRef | None = None
    database: str | None = None  # the attempt's database URL, asked for once
    database_asked: bool = False
    # stack root -> digest of the manifests its dependencies were last installed from
    installed: dict[str, str] = field(default_factory=dict)
    e2e: BrowserRun | None = None
    browser: BrowserLook | None = None
    # Reads a file as it was before the attempt (the agent runtime gives it): what tells the
    # attempt's own manifest entries from the ones the project had. None: sources not judged.
    base_text: BaseText | None = None

    async def manifest_changes(self, stack: Stack) -> tuple[list[manifests.Refusal], list[Any]]:
        """For a stack's manifests: the entries the attempt added that do not come from the
        registry, and the packages they name that the base did not."""
        if self.base_text is None:
            return [], []
        refused: list[manifests.Refusal] = []
        new: list[Any] = []
        root = stack.path(self.workdir)
        for name in MANIFESTS:
            path = root / name
            text_now = await asyncio.to_thread(_read, path)
            if text_now is None:
                continue
            relative = name if stack.root in {"", "."} else f"{stack.root.strip('/')}/{name}"
            before = await self.base_text(relative)
            if before == text_now:
                continue
            refused += manifests.refused_sources(relative, text_now, before)
            new += manifests.new_packages(relative, text_now, before)
        return refused, new

    async def sandbox(self) -> SandboxRef:
        if self.ref is None:
            self.ref = await self.sandboxes.open(
                organization_id=self.organization_id,
                project_id=self.project_id,
                workdir=self.workdir,
                kind="task",
                run_id=self.run_id,
                task_id=self.task_id,
                agent_execution_id=self.agent_execution_id,
            )
        return self.ref

    async def environment(self) -> dict[str, str]:
        """The attempt's own empty database, in the stack's environment (08 §C5). The same
        database serves every command of the attempt; empty before a stack is detected or when
        the backend has no database service."""
        adapter = detect(self.workdir)
        if adapter is None or not uses_database_service(adapter):
            return {}  # no stack yet, or one that cannot use the sandbox's PostgreSQL
        if not self.database_asked:
            # The sidecar joins the network of the image the backend's commands run in.
            self.database = await self.sandboxes.client.database(self.workdir, image=adapter.image)
            self.database_asked = True
        return adapter.database_env(self.database) if self.database is not None else {}

    def stacks(self) -> list[Stack]:
        backend = detect(self.workdir)
        front = frontend(self.workdir)
        return ([Stack(backend)] if backend is not None else []) + ([front] if front else [])

    def image(self, command: str) -> str | None:
        """The sandbox image that has ``command``: the image of the stack that allows it (a
        Node tool is not in the Python image). None = the backend's default image."""
        adapters = [s.adapter for s in self.stacks()] or list(ADAPTERS)
        return next((a.image for a in adapters if command in a.exec_commands), None)

    async def ensure_dependencies(self, ref: SandboxRef) -> list[dict[str, Any]]:
        """Install each stack's dependencies before a command, once per manifest content.

        An attempt's sandbox starts without the project's dependencies (they live in the
        container, not in the worktree), so the first ``pytest`` or ``npm test`` would fail on a
        missing module. Installs need the egress proxy; without it nothing is done. Returns the
        installs that failed, for the command's result."""
        if not self.sandboxes.client.egress:
            return []
        failed: list[dict[str, Any]] = []
        for stack in self.stacks():
            root = stack.path(self.workdir)
            command = stack.adapter.install_cmd(root)
            if command is None:
                continue
            digest = await asyncio.to_thread(_manifest_digest, root)
            if self.installed.get(stack.root) == digest:
                continue
            refused, new = await self.manifest_changes(stack)
            if refused:
                # Not installed: an entry the attempt wrote names a source outside the registry.
                self.installed[stack.root] = digest  # not asked again until a manifest changes
                failed.append(
                    {
                        "command": command[-6:],
                        "cwd": stack.root,
                        "status": "refused",
                        "exit_code": None,
                        "output": manifests.message(refused),
                        "refused": [r.as_dict() for r in refused[:20]],
                    }
                )
                continue
            exec_id, result = await self.sandboxes.exec(
                ref,
                command,
                origin="agent_tool",
                timeout_s=INSTALL_TIMEOUT_S,
                cwd=stack.root,
                agent_execution_id=self.agent_execution_id,
                egress=stack.adapter.egress_profile,
                image=stack.adapter.image,
            )
            self.installed[stack.root] = digest  # a failed install is not repeated unchanged
            if new and result.status == "exited" and result.exit_code == 0:
                await self.sandboxes.add_report(
                    ref, exec_id, {"kind": "new_dependencies", "packages": new[:200]}
                )
            if result.status != "exited" or result.exit_code != 0:
                failed.append(
                    {
                        "command": command,
                        "cwd": stack.root,
                        "status": result.status,
                        "exit_code": result.exit_code,
                        "output": result.output_tail,
                    }
                )
        return failed

    def losses(self) -> int:
        """How many of the work directory's sandboxes the client found lost so far."""
        count = getattr(self.sandboxes.client, "losses", None)
        return int(count(self.workdir)) if callable(count) else 0

    def lost(self) -> None:
        """The sandbox was lost: install again and ask for a new database on the next command."""
        self.installed.clear()
        self.database, self.database_asked = None, False

    async def close(self) -> None:
        if self.ref is not None:
            ref, self.ref = self.ref, None
            await self.sandboxes.close(ref)


def unavailable(exc: Exception) -> FileOpError:
    """The tool error of a sandbox that cannot run the command now: infrastructure, marked so
    the attempt's loop guards do not count it (:func:`aifp.agents.guards.infrastructure`)."""
    return FileOpError(
        "unavailable",
        f"the sandbox is unavailable, try again: {exc}"[:500],
        {"infrastructure": True},
    )


def _read(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_MANIFEST_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _manifest_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for name in MANIFESTS:
        path = root / name
        if path.is_file():
            digest.update(name.encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()


def combined(result: ExecResult) -> bytes:
    out = result.stdout.encode("utf-8", "replace")
    if result.stderr:
        out += b"\n--- stderr ---\n" + result.stderr.encode("utf-8", "replace")
    return out


def clip(output: bytes) -> str:
    """Head + tail with an explicit marker (04 §8.4); never a silent cut."""
    if len(output) <= HEAD_BYTES + TAIL_BYTES:
        return output.decode("utf-8", "replace")
    omitted = len(output) - HEAD_BYTES - TAIL_BYTES
    marker = (
        f"\n[truncated: {omitted} bytes omitted; read them with exec.logs "
        f"offset={HEAD_BYTES} length=16384]\n"
    )
    head = output[:HEAD_BYTES].decode("utf-8", "ignore")
    tail = output[-TAIL_BYTES:].decode("utf-8", "ignore")
    return head + marker + tail


async def _archive(access: ExecAccess, ref: SandboxRef, exec_id: UUID, output: bytes) -> str | None:
    if access.store is None:
        return None
    key = project_key(access.organization_id, access.project_id, "exec-logs", f"{exec_id}.log")

    def spill() -> Path:
        with tempfile.NamedTemporaryFile(prefix="aifp-exec-", suffix=".log", delete=False) as fh:
            fh.write(output)
            return Path(fh.name)

    path = await asyncio.to_thread(spill)
    try:
        await access.store.put_file(key, path, content_type="text/plain; charset=utf-8")
    finally:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    await access.sandboxes.set_log_ref(ref, exec_id, key)
    return key


async def run(access: ExecAccess, data: dict[str, Any]) -> dict[str, Any]:
    argv = [str(a) for a in data["argv"]]
    cwd = str(data.get("cwd") or ".")
    try:
        check(argv, exec_commands(access.workdir))
    except CommandDeniedError as exc:
        raise FileOpError("command_denied", str(exc)) from exc
    for tries in (1, 2):
        before = access.losses()
        try:
            ref = await access.sandbox()
            install_failures = await access.ensure_dependencies(ref)
            exec_id, result = await access.sandboxes.exec(
                ref,
                argv,
                origin="agent_tool",
                timeout_s=int(data["timeout_s"]),
                cwd=cwd,
                agent_execution_id=access.agent_execution_id,
                env=await access.environment() or None,
                image=access.image(argv[0]) if argv else None,
            )
            if access.losses() > before and tries == 1:
                # The runner lost the sandbox and it was made again under the command: it ran
                # without what was installed in the old one. Install again and run it again.
                access.lost()
                continue
            break
        except SandboxLostError as exc:
            # The runner lost the attempt's sandbox (restarted, reaped): the next command gets a
            # new one, without what was installed in the old one or its database. Once.
            access.lost()
            if tries == 2:
                raise unavailable(exc) from exc
        except SandboxUnavailableError as exc:
            raise unavailable(exc) from exc
    output = combined(result)
    archived = await _archive(access, ref, exec_id, output)
    return {
        **({"dependency_install_failed": install_failures} if install_failures else {}),
        "exec_ref": str(exec_id),
        "status": result.status,
        "exit_code": result.exit_code,
        "duration_ms": result.duration_ms,
        "output": clip(output),
        "output_bytes": len(output),
        "capture_truncated": result.output_truncated,
        "archived": archived is not None,
    }


async def logs(access: ExecAccess, data: dict[str, Any]) -> dict[str, Any]:
    exec_id = UUID(str(data["exec_ref"]))
    offset, length = int(data["offset"]), int(data["length"])
    async with (
        access.sandboxes.sessions() as session,
        tenant_transaction(session, user_id=None, org_id=access.organization_id),
    ):
        row = (
            await session.execute(
                text(
                    "SELECT log_ref, output_excerpt FROM sandbox_execs "
                    "WHERE id = :id AND project_id = :project"
                ),
                {"id": exec_id, "project": access.project_id},
            )
        ).first()
    if row is None:
        raise FileOpError("not_found", "no command with that exec_ref in this project")
    log_ref, excerpt = row
    if log_ref is None or access.store is None:
        return {
            "exec_ref": str(exec_id),
            "archived": False,
            "excerpt": excerpt or "",
            "message": "the full output was not archived; this is its end",
        }
    chunk, size = await access.store.read_range(str(log_ref), offset, length)
    end = offset + len(chunk)
    return {
        "exec_ref": str(exec_id),
        "offset": offset,
        "content": chunk.decode("utf-8", "replace"),
        "total_bytes": size,
        "next_offset": end if end < size else None,
    }

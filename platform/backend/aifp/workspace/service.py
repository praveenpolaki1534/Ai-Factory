"""WorkspaceService: the only code that writes to workspace git (08 §A15, ADR-008, 09 SC-11).

Layout per project (UUIDs only, never names): ``{root}/{org}/{project}/repo`` (the repository,
checked out on ``main``) and ``…/worktrees/`` (``<task_id>-a<n>`` per attempt, ``_run-<n>`` for
the run branch that merges happen in).

Refs (08 §A15.1): ``main`` (fast-forwarded only on run completion), ``aif/run/<n>`` (append-only),
``aif/task/<n>/<task_key>/a<n>`` (attempt branches: git cannot nest refs under the existing
branch ``aif/run/<n>``), tags ``aif/cp/<n>/<name>`` (checkpoints, immutable) and
``aif/baseline`` (imported sources, never moved or deleted).

Git runs as a subprocess with a fixed environment: no terminal prompts, no system or global
config, hooks disabled (``core.hooksPath`` points to an empty directory), ``core.autocrlf=false``
and a fixed author per role. Merges into a run branch are serialised per project in-process; the
task executor also holds the project's database advisory lock around them (08 §A15.2 step 6).
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from aifp.workspace import alembic
from aifp.workspace.paths import PathPolicyError, check_relative
from aifp.workspace.projection import COMMIT_MESSAGE, GENERATED_PATHS, PROJECTION_DIR

GIT_TIMEOUT_S = 120.0
PROTECTED_TAG = "aif/baseline"
# Where a migration keeps the imported application on its run branch (15 §5.4).
MIGRATION_SOURCE_DIR = "source"
AGENT_EMAIL = "agents@aifactory.invalid"
_REF_PART = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,120}$")
# Characters git refuses or misreads in an author name.
_PERSON_NAME = re.compile(r"[<>\x00-\x1f\x7f]+")


class WorkspaceError(Exception):
    """A git operation failed; ``stderr`` is kept for logs, never shown to tenants verbatim."""

    def __init__(self, message: str, *, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


@dataclass(frozen=True, slots=True)
class Worktree:
    path: Path
    branch: str
    base_commit: str


@dataclass(frozen=True, slots=True)
class MergeResult:
    merged: bool
    commit: str | None  # run-branch head after the merge
    fast_forward: bool = False
    conflicts: tuple[str, ...] = ()
    # Why it did not merge when no text conflicted: a migration graph the merge broke.
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class TreeFile:
    """A regular file in a commit's tree (``git ls-tree``)."""

    path: str
    blob: str
    size: int


@dataclass(frozen=True, slots=True)
class Commit:
    sha: str
    author: str
    subject: str
    timestamp: str


def run_branch(run_no: int) -> str:
    return f"aif/run/{run_no}"


def attempt_branch(run_no: int, task_key: str, attempt: int) -> str:
    if not _REF_PART.match(task_key):
        msg = f"task key {task_key!r} is not usable in a branch name"
        raise WorkspaceError(msg)
    return f"aif/task/{run_no}/{task_key}/a{attempt}"


class WorkspaceService:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self._merge_locks: dict[tuple[UUID, UUID], asyncio.Lock] = {}

    # --- layout ---------------------------------------------------------------------------------

    def project_dir(self, org_id: UUID, project_id: UUID) -> Path:
        return self.root / str(UUID(str(org_id))) / str(UUID(str(project_id)))

    def repo_dir(self, org_id: UUID, project_id: UUID) -> Path:
        return self.project_dir(org_id, project_id) / "repo"

    def worktrees_dir(self, org_id: UUID, project_id: UUID) -> Path:
        return self.project_dir(org_id, project_id) / "worktrees"

    # --- git ------------------------------------------------------------------------------------

    def _env(self, author: str | None = None, person: str | None = None) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if key in {"PATH", "SYSTEMROOT", "TEMP", "TMP", "LANG", "LC_ALL", "COMSPEC"}
        }
        name = f"AI Factory {author}" if author else "AI Factory"
        if person:  # a person's own action (a restore): their display name (13 §2.16)
            name = _PERSON_NAME.sub(" ", person).strip()[:100] or name
        env.update(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "HOME": str(self.root),
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": AGENT_EMAIL,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": AGENT_EMAIL,
            }
        )
        return env

    async def git(
        self,
        cwd: Path,
        *args: str,
        author: str | None = None,
        person: str | None = None,
        check: bool = True,
    ) -> tuple[int, str, str]:
        code, out, err = await self._run(cwd, args, author=author, person=person)
        stdout, stderr = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
        if check and code != 0:
            raise WorkspaceError(f"git {args[0]} failed", stderr=stderr[-2000:])
        return code, stdout, stderr

    async def git_bytes(self, cwd: Path, *args: str, stdin: bytes | None = None) -> bytes:
        """Raw stdout of a git command that must succeed (NUL-separated listings, blobs)."""
        code, out, err = await self._run(cwd, args, stdin=stdin)
        if code != 0:
            stderr = err.decode("utf-8", "replace")
            raise WorkspaceError(f"git {args[0]} failed", stderr=stderr[-2000:])
        return out

    async def _run(
        self,
        cwd: Path,
        args: Sequence[str],
        *,
        author: str | None = None,
        person: str | None = None,
        stdin: bytes | None = None,
    ) -> tuple[int, bytes, bytes]:
        hooks = self.root / ".no-hooks"
        hooks.mkdir(parents=True, exist_ok=True)
        process = await asyncio.create_subprocess_exec(
            "git",
            "-c",
            f"core.hooksPath={hooks.as_posix()}",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.longpaths=true",  # Windows development hosts
            "-c",
            "core.quotepath=false",
            "-c",
            "advice.detachedHead=false",
            *args,
            cwd=str(cwd),
            env=self._env(author, person),
            stdin=asyncio.subprocess.PIPE if stdin is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(process.communicate(stdin), GIT_TIMEOUT_S)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise WorkspaceError(f"git {args[0]} timed out") from None
        return process.returncode or 0, out, err

    async def rev_parse(self, cwd: Path, ref: str) -> str | None:
        code, out, _ = await self.git(
            cwd, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False
        )
        return out.strip() if code == 0 else None

    async def tree_of(self, cwd: Path, commit: str) -> str | None:
        """The hash of ``commit``'s tree: the same for two commits with the same files, whatever
        their history (a merge commit that changes nothing). None when it cannot be read."""
        code, out, _ = await self.git(
            cwd, "rev-parse", "--verify", "--quiet", f"{commit}^{{tree}}", check=False
        )
        return out.strip() if code == 0 and out.strip() else None

    # --- repository and branches ----------------------------------------------------------------

    async def ensure_repo(self, org_id: UUID, project_id: UUID) -> Path:
        """Create the project repository with an initial commit on ``main`` (idempotent)."""
        repo = self.repo_dir(org_id, project_id)
        if (repo / ".git").is_dir():
            await asyncio.to_thread(_ensure_excludes, repo)
            return repo
        repo.mkdir(parents=True, exist_ok=True)
        self.worktrees_dir(org_id, project_id).mkdir(parents=True, exist_ok=True)
        await self.git(repo, "init", "--initial-branch=main", "--quiet")
        await asyncio.to_thread(_ensure_excludes, repo)
        await self.git(
            repo, "commit", "--allow-empty", "--quiet", "-m", "Initial commit", author="workspace"
        )
        return repo

    async def import_baseline(
        self, org_id: UUID, project_id: UUID, extract: Callable[[Path], int]
    ) -> tuple[str, int]:
        """Commit imported sources on ``main`` and tag them ``aif/baseline`` (08 §A15, Mode B/C).

        ``extract`` writes the files into the directory it is given and returns how many it
        wrote. Only an empty repository takes a baseline: one with a baseline tag, or with
        anything but the initial commit, is refused. A failed import leaves the repository
        empty again. Returns the baseline commit and the number of files written."""
        repo = await self.ensure_repo(org_id, project_id)
        _, count, _ = await self.git(repo, "rev-list", "--count", "main")
        tagged = await self.rev_parse(repo, f"refs/tags/{PROTECTED_TAG}")
        if tagged is not None or count.strip() != "1":
            msg = "the repository already has content"
            raise WorkspaceError(msg)
        try:
            written = await asyncio.to_thread(extract, repo)
            await self.git(repo, "add", "--all")
            code, _, _ = await self.git(repo, "diff", "--cached", "--quiet", check=False)
            if code == 0:
                msg = "the archive has no files to import"
                raise WorkspaceError(msg)
            await self.git(repo, "commit", "--quiet", "-m", "Import sources", author="workspace")
        except BaseException:
            # Back to the initial commit, with nothing left in the working directory.
            await self.git(repo, "reset", "--hard", "--quiet", "HEAD", check=False)
            await self.git(repo, "clean", "-fdx", "--quiet", check=False)
            raise
        commit = await self.rev_parse(repo, "main")
        assert commit is not None
        await self.tag(org_id, project_id, PROTECTED_TAG, commit, "Imported sources")
        return commit, written

    async def ensure_run_branch(self, org_id: UUID, project_id: UUID, run_no: int) -> str:
        """``aif/run/<n>`` from ``main`` if missing, checked out in ``worktrees/_run-<n>``."""
        repo = await self.ensure_repo(org_id, project_id)
        branch = run_branch(run_no)
        path = self.worktrees_dir(org_id, project_id) / f"_run-{run_no}"
        if await self.rev_parse(repo, branch) is None:
            await self.git(repo, "branch", branch, "main")
        if not path.exists():
            await self.git(repo, "worktree", "add", "--quiet", str(path), branch)
        head = await self.rev_parse(repo, branch)
        assert head is not None
        return head

    def run_worktree(self, org_id: UUID, project_id: UUID, run_no: int) -> Path:
        return self.worktrees_dir(org_id, project_id) / f"_run-{run_no}"

    async def add_worktree(
        self,
        org_id: UUID,
        project_id: UUID,
        *,
        run_no: int,
        task_id: UUID,
        task_key: str,
        attempt: int,
    ) -> Worktree:
        """A fresh attempt worktree at the run-branch head (08 §A15.2 steps 1-2).

        Re-adding an existing attempt worktree resets it to the run-branch head; uncommitted writes
        are discarded. A lost worker's attempt is normally continued instead
        (:meth:`resume_worktree`, :meth:`commit_wip`); the reset is the fallback.
        """
        repo = await self.ensure_repo(org_id, project_id)
        base = await self.ensure_run_branch(org_id, project_id, run_no)
        branch = attempt_branch(run_no, task_key, attempt)
        path = self.worktrees_dir(org_id, project_id) / f"{UUID(str(task_id))}-a{attempt}"
        if path.exists():
            await self.remove_worktree(org_id, project_id, path)
        await self.git(repo, "worktree", "add", "--quiet", "-B", branch, str(path), base)
        return Worktree(path=path, branch=branch, base_commit=base)

    async def carry_over(
        self, worktree: Worktree, commit: str, *, role: str, attempt: int
    ) -> list[str] | None:
        """Bring an earlier attempt's commit into a fresh attempt worktree, so a retry continues
        from that work instead of redoing it; the paths it changes against the base, or None.

        The commit is merged into the attempt branch (a fast-forward when the run branch has not
        moved since that attempt started). ``base_commit`` stays the run-branch head the worktree
        was made at, so the attempt's diff, its gates and its merge cover the earlier work and
        the new work together. None when the commit is gone or conflicts with what the run
        branch gained since: the merge is aborted and the worktree stays at the run-branch head.
        """
        if await self.rev_parse(worktree.path, commit) is None:
            return None
        code, _, _ = await self.git(
            worktree.path,
            "merge",
            "--quiet",
            "--no-edit",
            "-X",
            "patience",
            "-m",
            f"Carry over attempt {attempt}",
            commit,
            author=role,
            check=False,
        )
        if code != 0:
            await self.git(worktree.path, "merge", "--abort", check=False)
            await self.git(worktree.path, "reset", "--hard", "--quiet", worktree.base_commit)
            return None
        _, names, _ = await self.git(
            worktree.path, "diff", "--name-only", "--no-renames", worktree.base_commit, "HEAD"
        )
        return sorted(line for line in names.splitlines() if line)

    async def resume_worktree(
        self,
        org_id: UUID,
        project_id: UUID,
        *,
        run_no: int,
        task_id: UUID,
        task_key: str,
        attempt: int,
        base_commit: str,
    ) -> Worktree | None:
        """The attempt's existing worktree, for a continuation after a lost worker (14 §12.2).

        None when it is gone (another host, a cleaned volume) or not on the attempt branch; the
        caller then starts from a fresh worktree.
        """
        path = self.worktrees_dir(org_id, project_id) / f"{UUID(str(task_id))}-a{attempt}"
        if not await asyncio.to_thread(path.is_dir):
            return None
        branch = attempt_branch(run_no, task_key, attempt)
        code, out, _ = await self.git(path, "rev-parse", "--abbrev-ref", "HEAD", check=False)
        if code != 0 or out.strip() != branch:
            return None
        return Worktree(path=path, branch=branch, base_commit=base_commit)

    async def commit_wip(
        self,
        worktree: Worktree,
        *,
        role: str,
        title: str,
        task_id: UUID,
        attempt: int,
        interrupted_execution_id: UUID,
    ) -> str | None:
        """Save an interrupted attempt's uncommitted work on its branch (14 §12.2); None if clean.

        The worker that held the attempt is gone (its job lease expired), so a lock file it left
        in the worktree's git directory is stale and removed first.
        """
        _, gitdir, _ = await self.git(worktree.path, "rev-parse", "--absolute-git-dir")
        await asyncio.to_thread((Path(gitdir.strip()) / "index.lock").unlink, missing_ok=True)
        await self.git(worktree.path, "add", "--all")
        code, _, _ = await self.git(worktree.path, "diff", "--cached", "--quiet", check=False)
        if code == 0:
            return None
        lines = [
            f"[wip] [{role}] {title}",
            "",
            f"Task: {task_id}",
            f"Attempt: {attempt}",
            f"Agent-Execution: {interrupted_execution_id}",
            "Interrupted: worker_lost",
        ]
        await self.git(worktree.path, "commit", "--quiet", "-m", "\n".join(lines), author=role)
        return await self.rev_parse(worktree.path, "HEAD")

    async def remove_worktree(self, org_id: UUID, project_id: UUID, path: Path) -> None:
        """Remove the worktree; its branch is kept for forensics (08 §A10 step 6)."""
        repo = self.repo_dir(org_id, project_id)
        code, _, _ = await self.git(repo, "worktree", "remove", "--force", str(path), check=False)
        if code != 0 and await asyncio.to_thread(path.exists):
            await asyncio.to_thread(shutil.rmtree, path, True)
        await self.git(repo, "worktree", "prune", check=False)

    def preview_worktree(self, org_id: UUID, project_id: UUID, preview: str) -> Path:
        """One directory per preview session (``preview`` is its public id). A stopping preview
        and the next one never share a directory, so the old one's cleanup (its sandboxes, its
        files) cannot reach the new one."""
        return self.worktrees_dir(org_id, project_id) / f"_preview-{preview}"

    async def checkout_preview(
        self, org_id: UUID, project_id: UUID, commit: str, preview: str
    ) -> Path:
        """A detached worktree at ``commit`` for a preview (08 §D2). A preview runs a commit,
        not a branch: nothing it writes can reach the history. Checking the same preview out
        again replaces its directory."""
        repo = await self.ensure_repo(org_id, project_id)
        path = self.preview_worktree(org_id, project_id, preview)
        if await asyncio.to_thread(path.exists):
            await self.remove_worktree(org_id, project_id, path)
        await self.git(repo, "worktree", "prune", check=False)
        await self.git(repo, "worktree", "add", "--quiet", "--detach", str(path), commit)
        return path

    async def checkout_source(
        self, org_id: UUID, project_id: UUID, commit: str, run_no: int
    ) -> Path:
        """A detached worktree at ``commit`` where a migration records its source application's
        answers (15 §5.8): the application as imported, outside the run branch, so nothing the
        recording installs or builds can reach a commit. Callers remove it afterwards."""
        repo = await self.ensure_repo(org_id, project_id)
        path = self.worktrees_dir(org_id, project_id) / f"_record-{run_no}"
        if await asyncio.to_thread(path.exists):
            await self.remove_worktree(org_id, project_id, path)
        await self.git(repo, "worktree", "prune", check=False)
        await self.git(repo, "worktree", "add", "--quiet", "--detach", str(path), commit)
        return path

    # --- commits and merges ---------------------------------------------------------------------

    async def commit_attempt(
        self,
        worktree: Worktree,
        *,
        role: str,
        title: str,
        task_id: UUID,
        attempt: int,
        agent_execution_id: UUID | None = None,
    ) -> str | None:
        """Commit everything in the worktree (08 §A15.2 step 4); None when nothing changed."""
        await self.git(worktree.path, "add", "--all")
        code, _, _ = await self.git(worktree.path, "diff", "--cached", "--quiet", check=False)
        if code == 0:
            return None
        lines = [f"[{role}] {title}", "", f"Task: {task_id}", f"Attempt: {attempt}"]
        if agent_execution_id is not None:
            lines.append(f"Agent-Execution: {agent_execution_id}")
        await self.git(worktree.path, "commit", "--quiet", "-m", "\n".join(lines), author=role)
        sha = await self.rev_parse(worktree.path, "HEAD")
        assert sha is not None
        return sha

    async def merge_attempt(
        self, org_id: UUID, project_id: UUID, *, run_no: int, branch: str, title: str
    ) -> MergeResult:
        """Merge an attempt branch into the run branch (08 §A15.2 step 6, §A15.3).

        Fast-forward when possible, otherwise ``--no-ff -X patience``. A textual conflict is
        aborted and reported; the run branch is left unchanged. So is a merge that leaves an
        Alembic project with more heads, or more duplicate revision ids, than before
        (:mod:`aifp.workspace.alembic`): it is undone and reported as a conflict in those
        migration files, with the ``reason``, so it is resolved like one.
        """
        key = (UUID(str(org_id)), UUID(str(project_id)))
        lock = self._merge_locks.setdefault(key, asyncio.Lock())
        async with lock:
            await self.ensure_run_branch(org_id, project_id, run_no)
            run_tree = self.run_worktree(org_id, project_id, run_no)
            await self._settle_run_tree(run_tree)
            before = await self.rev_parse(run_tree, "HEAD")
            assert before is not None
            graphs = await asyncio.to_thread(alembic.environments, run_tree)
            code, _, _ = await self.git(
                run_tree, "merge", "--ff-only", "--quiet", branch, check=False
            )
            if code == 0:
                broken = await self._migrations_broken(run_tree, before, graphs)
                if broken is not None:
                    return broken
                return MergeResult(True, await self.rev_parse(run_tree, "HEAD"), fast_forward=True)
            code, _, _ = await self.git(
                run_tree,
                "merge",
                "--no-ff",
                "-X",
                "patience",
                "--quiet",
                "-m",
                f"Merge {branch}: {title}",
                branch,
                author="integrator",
                check=False,
            )
            if code == 0:
                broken = await self._migrations_broken(run_tree, before, graphs)
                if broken is not None:
                    return broken
                return MergeResult(True, await self.rev_parse(run_tree, "HEAD"))
            _, out, _ = await self.git(
                run_tree, "diff", "--name-only", "--diff-filter=U", check=False
            )
            await self.git(run_tree, "merge", "--abort", check=False)
            conflicts = tuple(line for line in out.splitlines() if line)
            return MergeResult(False, await self.rev_parse(run_tree, "HEAD"), conflicts=conflicts)

    async def _migrations_broken(
        self, run_tree: Path, before: str, graphs: list[alembic.Graph]
    ) -> MergeResult | None:
        """Undo the merge just made when it broke an Alembic revision graph (two heads after
        two tasks each added a migration on the same parent); None when it broke nothing."""
        after = await asyncio.to_thread(alembic.environments, run_tree)
        problems = alembic.problems(graphs, after)
        if not problems:
            return None
        await self.git(run_tree, "reset", "--hard", "--quiet", before)
        return MergeResult(
            False, before, conflicts=tuple(alembic.paths(after)), reason="; ".join(problems)
        )

    async def _settle_run_tree(self, run_tree: Path) -> None:
        """Undo what a worker that died mid-merge left in the run worktree (08 §A14).

        Every writer of the run worktree holds the project's merge lock, so an in-progress merge
        or an index lock found here belongs to a dead process."""
        _, gitdir, _ = await self.git(run_tree, "rev-parse", "--absolute-git-dir")
        git_path = Path(gitdir.strip())
        await asyncio.to_thread((git_path / "index.lock").unlink, missing_ok=True)
        if await asyncio.to_thread((git_path / "MERGE_HEAD").exists):
            await self.git(run_tree, "merge", "--abort", check=False)

    async def merged_at(
        self, org_id: UUID, project_id: UUID, *, run_no: int, commit: str
    ) -> str | None:
        """Where ``commit`` entered the run branch: itself after a fast-forward, else the merge
        commit on the branch's first-parent line that brought it in. None if it is not merged."""
        repo = self.repo_dir(org_id, project_id)

        async def contains(ref: str) -> bool:
            code, _, _ = await self.git(
                repo, "merge-base", "--is-ancestor", commit, ref, check=False
            )
            return code == 0

        branch = run_branch(run_no)
        if not await contains(branch):
            return None
        _, out, _ = await self.git(repo, "rev-list", "--first-parent", "--reverse", branch)
        line = out.split()  # oldest first; once one contains the commit, all later ones do
        if commit in line:
            return commit
        low, high = 0, len(line) - 1
        while low < high:
            middle = (low + high) // 2
            if await contains(line[middle]):
                high = middle
            else:
                low = middle + 1
        return line[low]

    async def fast_forward_main(self, org_id: UUID, project_id: UUID, run_no: int) -> str:
        """Move ``main`` to the run-branch head; fast-forward only, never forced (08 §A15.1)."""
        repo = self.repo_dir(org_id, project_id)
        code, _, err = await self.git(
            repo, "merge", "--ff-only", "--quiet", run_branch(run_no), check=False
        )
        if code != 0:
            msg = "main has moved since the run started; it cannot be fast-forwarded"
            raise WorkspaceError(msg, stderr=err[-2000:])
        sha = await self.rev_parse(repo, "main")
        assert sha is not None
        return sha

    async def commit_context(
        self, org_id: UUID, project_id: UUID, run_no: int, files: Mapping[str, bytes]
    ) -> str | None:
        """Write the ``.ai-factory/`` projection on the run branch as one commit (14 §10.3).

        The single writer of ``.ai-factory/``: agents are denied it by the path policy. Only the
        given files are written and staged; anything else in the run worktree is left alone. Returns
        the new commit, or None when the files already match (rendering is deterministic). Callers
        hold the project's merge advisory lock, as for merges.
        """
        for rel in files:
            if check_relative(rel).split("/", 1)[0] != PROJECTION_DIR:
                msg = f"{rel!r} is outside {PROJECTION_DIR}/"
                raise WorkspaceError(msg)
        key = (UUID(str(org_id)), UUID(str(project_id)))
        lock = self._merge_locks.setdefault(key, asyncio.Lock())
        async with lock:
            await self.ensure_run_branch(org_id, project_id, run_no)
            tree = self.run_worktree(org_id, project_id, run_no)

            def write() -> None:
                for rel, data in sorted(files.items()):
                    target = tree / rel
                    if target.is_file() and target.read_bytes() == data:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)

            await asyncio.to_thread(write)
            paths = sorted(files)
            await self.git(tree, "add", "--", *paths)
            code, _, _ = await self.git(
                tree, "diff", "--cached", "--quiet", "--", *paths, check=False
            )
            if code == 0:
                return None
            await self.git(tree, "commit", "--quiet", "-m", COMMIT_MESSAGE, "--", *paths)
            return await self.rev_parse(tree, "HEAD")

    async def commit_generated(
        self,
        org_id: UUID,
        project_id: UUID,
        run_no: int,
        files: Mapping[str, bytes],
        *,
        remove: Sequence[str] = (),
        message: str,
    ) -> str | None:
        """Write the platform's generated documents on the run branch as one commit (G-17): the
        API reference, the data model and the release notes. Only the paths in
        :data:`GENERATED_PATHS` may be written or removed, and nothing else in the run worktree
        is touched. ``remove`` deletes a generated file that is no longer produced.
        Returns the new commit, or None when the tree already matches (the documents are
        deterministic). Callers hold the project's merge advisory lock, as for merges."""
        paths = sorted({*files, *remove})
        for rel in paths:
            if check_relative(rel) not in GENERATED_PATHS:
                msg = f"{rel!r} is not one of the platform's generated documents"
                raise WorkspaceError(msg)
        if not paths:
            return None
        key = (UUID(str(org_id)), UUID(str(project_id)))
        lock = self._merge_locks.setdefault(key, asyncio.Lock())
        async with lock:
            await self.ensure_run_branch(org_id, project_id, run_no)
            tree = self.run_worktree(org_id, project_id, run_no)

            def write() -> list[str]:
                touched = sorted(files)
                for rel, data in sorted(files.items()):
                    target = tree / rel
                    if target.is_file() and target.read_bytes() == data:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                for rel in remove:
                    if rel not in files and (tree / rel).is_file():
                        (tree / rel).unlink()
                        touched.append(rel)
                return touched

            touched = await asyncio.to_thread(write)
            if not touched:
                return None  # nothing to write, and nothing that was there to remove
            # --all: additions, changes and the removals, for these paths only.
            await self.git(tree, "add", "--all", "--", *touched)
            code, _, _ = await self.git(
                tree, "diff", "--cached", "--quiet", "--", *touched, check=False
            )
            if code == 0:
                return None
            await self.git(tree, "commit", "--quiet", "-m", message, "--", *touched)
            return await self.rev_parse(tree, "HEAD")

    async def prepare_migration(
        self, org_id: UUID, project_id: UUID, run_no: int, files: Mapping[str, bytes]
    ) -> str:
        """The run branch of a migration (15 §5.4): the imported application moved, as it is,
        into ``source/`` (``git mv``, so its history follows), and ``files`` (the migration's
        documents) written, in one commit. The target is then built at the root, where gates,
        previews and exports expect an application. Idempotent: on a branch already prepared
        only changed documents are committed. Returns the branch head."""
        for rel in files:
            if check_relative(rel).split("/", 1)[0] in {MIGRATION_SOURCE_DIR, PROJECTION_DIR}:
                msg = f"{rel!r} may not be written by the migration's preparation"
                raise WorkspaceError(msg)
        key = (UUID(str(org_id)), UUID(str(project_id)))
        lock = self._merge_locks.setdefault(key, asyncio.Lock())
        async with lock:
            await self.ensure_run_branch(org_id, project_id, run_no)
            tree = self.run_worktree(org_id, project_id, run_no)
            _, listing, _ = await self.git(tree, "ls-tree", "--name-only", "HEAD")
            entries = [e for e in listing.splitlines() if e]
            if MIGRATION_SOURCE_DIR not in entries:
                moving = [e for e in entries if e not in {PROJECTION_DIR, ".gitignore"}]
                if moving:
                    await asyncio.to_thread((tree / MIGRATION_SOURCE_DIR).mkdir, 0o755, True)
                    for entry in moving:
                        await self.git(tree, "mv", "--", entry, f"{MIGRATION_SOURCE_DIR}/{entry}")

            def write() -> None:
                for rel, data in sorted(files.items()):
                    target = tree / rel
                    if target.is_file() and target.read_bytes() == data:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)

            await asyncio.to_thread(write)
            if files:
                await self.git(tree, "add", "--", *sorted(files))
            code, _, _ = await self.git(tree, "diff", "--cached", "--quiet", check=False)
            if code != 0:
                await self.git(
                    tree,
                    "commit",
                    "--quiet",
                    "-m",
                    f"Prepare the migration: the application moves to {MIGRATION_SOURCE_DIR}/",
                    author="workspace",
                )
            head = await self.rev_parse(tree, "HEAD")
            assert head is not None
            return head

    # --- trees and blobs (the code index, 14 §7.2-7.3) -------------------------------------------

    async def tree(self, org_id: UUID, project_id: UUID, commit: str) -> list[TreeFile]:
        """The regular files at ``commit``; symlinks and submodules are left out."""
        repo = self.repo_dir(org_id, project_id)
        out = await self.git_bytes(repo, "ls-tree", "-r", "-z", "--long", "--full-tree", commit)
        files: list[TreeFile] = []
        for record in out.split(b"\0"):
            meta, _, path = record.partition(b"\t")
            fields = meta.split()
            if len(fields) != 4 or fields[1] != b"blob" or fields[0] not in {b"100644", b"100755"}:
                continue
            files.append(
                TreeFile(path.decode("utf-8", "replace"), fields[2].decode(), int(fields[3]))
            )
        return files

    async def changed_paths(
        self, org_id: UUID, project_id: UUID, old: str, new: str
    ) -> tuple[list[str], list[str]]:
        """Files that differ between two commits: (added or modified, deleted)."""
        repo = self.repo_dir(org_id, project_id)
        out = await self.git_bytes(repo, "diff", "--name-status", "-z", "--no-renames", old, new)
        return _name_status(out)

    async def read_blobs(
        self, org_id: UUID, project_id: UUID, blobs: Sequence[str]
    ) -> dict[str, bytes]:
        """Blob contents by id (``git cat-file --batch``); unknown ids are left out."""
        wanted = list(dict.fromkeys(blobs))
        if not wanted:
            return {}
        repo = self.repo_dir(org_id, project_id)
        out = await self.git_bytes(
            repo, "cat-file", "--batch", stdin=("\n".join(wanted) + "\n").encode("ascii")
        )
        contents: dict[str, bytes] = {}
        at = 0
        while at < len(out):
            newline = out.index(b"\n", at)
            header = out[at:newline].split()
            at = newline + 1
            if len(header) != 3:  # "<id> missing"
                continue
            size = int(header[2])
            contents[header[0].decode()] = out[at : at + size]
            at += size + 1
        return contents

    async def read_files(
        self,
        org_id: UUID,
        project_id: UUID,
        commit: str,
        paths: Sequence[str],
        *,
        max_bytes: int = 2 * 1024 * 1024,
    ) -> dict[str, bytes]:
        """Files of a commit by path (``git cat-file --batch`` of ``<commit>:<path>``). A path
        that is not a file in the commit, is not a valid workspace path or is larger than
        ``max_bytes`` is left out."""
        wanted: list[str] = []
        for path in dict.fromkeys(paths):
            try:
                if check_relative(path) == path:
                    wanted.append(path)
            except PathPolicyError:
                continue
        if not wanted:
            return {}
        repo = self.repo_dir(org_id, project_id)
        names = "".join(f"{commit}:{path}\n" for path in wanted)
        out = await self.git_bytes(repo, "cat-file", "--batch", stdin=names.encode("utf-8"))
        contents: dict[str, bytes] = {}
        at = 0
        for path in wanted:  # one answer per name, in order
            if at >= len(out):
                break
            newline = out.index(b"\n", at)
            header = out[at:newline].split()
            at = newline + 1
            # "<id> <type> <size>" and the content, or "<name> missing".
            if len(header) != 3 or not header[2].isdigit() or header[1] == b"missing":
                continue
            size = int(header[2])
            if header[1] == b"blob" and size <= max_bytes:
                contents[path] = out[at : at + size]
            at += size + 1
        return contents

    async def worktree_changes(self, path: Path, base: str | None) -> tuple[list[str], list[str]]:
        """A worktree's files that differ from ``base``, untracked files included:
        (added or modified, deleted). Without a base, every file counts as added."""
        others = await self.git_bytes(path, "ls-files", "-z", "--others", "--exclude-standard")
        untracked = [p.decode("utf-8", "replace") for p in others.split(b"\0") if p]
        if base is None:
            tracked = await self.git_bytes(path, "ls-files", "-z", "--cached")
            files = [p.decode("utf-8", "replace") for p in tracked.split(b"\0") if p]
            return sorted({*files, *untracked}), []
        out = await self.git_bytes(path, "diff", "--name-status", "-z", "--no-renames", base)
        changed, deleted = _name_status(out)
        added = {*changed, *untracked}
        return sorted(added), sorted(set(deleted) - added)

    # --- history and checkpoints ----------------------------------------------------------------

    async def diff(
        self, org_id: UUID, project_id: UUID, base: str, head: str, paths: tuple[str, ...] = ()
    ) -> str:
        repo = self.repo_dir(org_id, project_id)
        _, out, _ = await self.git(
            repo, "diff", "--no-color", "--no-ext-diff", base, head, "--", *paths
        )
        return out

    async def log(self, org_id: UUID, project_id: UUID, ref: str, limit: int = 20) -> list[Commit]:
        repo = self.repo_dir(org_id, project_id)
        _, out, _ = await self.git(
            repo,
            "log",
            f"--max-count={max(1, min(limit, 200))}",
            "--format=%H%x1f%an%x1f%s%x1f%cI",
            ref,
        )
        commits = []
        for line in out.splitlines():
            sha, author, subject, when = line.split("\x1f")
            commits.append(Commit(sha, author, subject, when))
        return commits

    async def delete_project(self, org_id: UUID, project_id: UUID) -> bool:
        """Remove a purged project's repository and worktrees (05 §11 step 3.2). Git keeps its
        objects read-only, so those are made writable first. Returns whether anything was there."""
        key = (UUID(str(org_id)), UUID(str(project_id)))
        removed = await asyncio.to_thread(_remove_tree, self.project_dir(org_id, project_id))
        self._merge_locks.pop(key, None)
        return removed

    async def delete_organization(self, org_id: UUID) -> bool:
        """Remove what is left of a purged organization's directory (05 §11 step 4), once its
        projects are gone. Returns whether anything was there."""
        return await asyncio.to_thread(_remove_tree, self.root / str(UUID(str(org_id))))

    async def restore_main(
        self, org_id: UUID, project_id: UUID, commit: str, *, message: str, person: str
    ) -> str:
        """Bring ``main`` back to ``commit``'s files with a **new** commit on top of it, authored
        by ``person`` (08 §A15.5): ``main`` only moves forward, so no history is lost and the
        restore can itself be restored. Returns the new commit."""
        repo = self.repo_dir(org_id, project_id)
        key = (UUID(str(org_id)), UUID(str(project_id)))
        lock = self._merge_locks.setdefault(key, asyncio.Lock())
        async with lock:
            head = await self.rev_parse(repo, "main")
            _, tree, _ = await self.git(repo, "rev-parse", "--verify", f"{commit}^{{tree}}")
            if head is None:
                msg = "the repository has no main branch"
                raise WorkspaceError(msg)
            _, new, _ = await self.git(
                repo, "commit-tree", tree.strip(), "-p", head, "-m", message, person=person
            )
            new = new.strip()
            # ``repo`` has ``main`` checked out: a fast-forward moves the branch and its files.
            await self.git(repo, "merge", "--ff-only", "--quiet", new)
            return new

    async def tag(
        self, org_id: UUID, project_id: UUID, name: str, commit: str, message: str
    ) -> None:
        """Annotated, immutable tags: an existing tag is never moved (08 §A15.5, §A16)."""
        if not name.startswith(("aif/cp/", "aif/baseline")):
            msg = f"tag {name!r} is outside the checkpoint namespace"
            raise WorkspaceError(msg)
        repo = self.repo_dir(org_id, project_id)
        if await self.rev_parse(repo, f"refs/tags/{name}") is not None:
            msg = f"tag {name} exists and is immutable"
            raise WorkspaceError(msg)
        await self.git(repo, "tag", "--annotate", "-m", message, name, commit, author="workspace")


def _name_status(out: bytes) -> tuple[list[str], list[str]]:
    """Parse ``git diff --name-status -z --no-renames``: (added or modified, deleted)."""
    fields = out.split(b"\0")
    changed: list[str] = []
    deleted: list[str] = []
    for status, path in zip(fields[0::2], fields[1::2], strict=False):
        if not status or not path:
            continue
        (deleted if status.startswith(b"D") else changed).append(path.decode("utf-8", "replace"))
    return changed, deleted


# What gates and tools leave in a worktree and must never be committed, whatever the project's
# own .gitignore says: installed dependencies, bytecode, build caches and the platform's files.
PLATFORM_EXCLUDES = (
    "node_modules/",
    "__pycache__/",
    "*.pyc",
    ".venv/",
    ".pytest_cache/",
    ".aifp-*",
)
_EXCLUDE_MARK = "# aifp: platform excludes"


def _ensure_excludes(repo: Path) -> None:
    """Keep the platform's patterns in ``.git/info/exclude``, which every worktree shares."""
    path = repo / ".git" / "info" / "exclude"
    current = path.read_text(encoding="utf-8") if path.is_file() else ""
    if _EXCLUDE_MARK in current:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    block = "\n".join([_EXCLUDE_MARK, *PLATFORM_EXCLUDES]) + "\n"
    path.write_text(
        current + ("" if current.endswith("\n") or not current else "\n") + block, encoding="utf-8"
    )


def _remove_tree(path: Path) -> bool:
    """Remove ``path`` and everything under it. Git keeps its objects read-only, so those are made
    writable first. Returns whether anything was there."""
    if not path.exists():
        return False

    def writable(function: Callable[..., object], name: str, _exc: BaseException) -> None:
        Path(name).chmod(0o700)
        function(name)

    shutil.rmtree(path, onexc=writable)
    return True

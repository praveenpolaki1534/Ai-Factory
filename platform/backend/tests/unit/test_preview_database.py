"""A preview's database (08 §D2): the sandbox's PostgreSQL where the stack can use it, else a
SQLite file in the preview's worktree, named the way the stack names one. ASP.NET Core never
gets the sidecar (EF Core names its provider in code): its migrations run on a SQLite file
through the connection string the application reads."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

from aifp.adapters.aspnetcore import AspNetCoreAdapter
from aifp.adapters.base import TechnologyAdapter
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.preview.service import SQLITE_FILE, PreviewManager
from aifp.sandbox.client import ExecResult
from aifp.sandbox.service import SandboxRef

SERVER = "postgresql://preview:secret@db:5432/preview"


@dataclass
class Client:
    """The sandbox backend: a database service when ``server`` is set."""

    server: str | None
    asked: list[str | None] = field(default_factory=list)

    async def database(self, workdir: Path, image: str | None = None) -> str | None:
        self.asked.append(image)
        return self.server


@dataclass
class Sandboxes:
    client: Client
    runs: list[tuple[list[str], dict[str, str], str | None]] = field(default_factory=list)

    async def exec(
        self, ref: SandboxRef, argv: list[str], **options: Any
    ) -> tuple[None, ExecResult]:
        self.runs.append((argv, options["env"], options["image"]))
        return None, ExecResult("exited", 0, "", "", 1)


async def database(
    root: Path, adapter: TechnologyAdapter, server: str | None
) -> tuple[dict[str, str], str | None, Sandboxes]:
    sandboxes = Sandboxes(Client(server))
    manager = PreviewManager(
        sessions=cast(Any, None), sandboxes=cast(Any, sandboxes), workspace=cast(Any, None)
    )
    ref = SandboxRef(uuid4(), uuid4(), uuid4(), None, None, root)
    env, problem = await manager._database(UUID(int=1), ref, adapter, ".")
    return env, problem, sandboxes


def dotnet_project(root: Path) -> None:
    (root / "Shop.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk.Web" />', encoding="utf-8")
    (root / "Program.cs").write_text(
        'var db = builder.Configuration.GetConnectionString("Shop");', encoding="utf-8"
    )
    (root / "Migrations").mkdir()
    (root / "Migrations" / "ShopContextModelSnapshot.cs").write_text("", encoding="utf-8")
    (root / "Migrations" / "20260101000000_Init.cs").write_text("", encoding="utf-8")


async def test_aspnet_core_gets_a_sqlite_file_through_its_connection_string(
    tmp_path: Path,
) -> None:
    dotnet_project(tmp_path)
    adapter = AspNetCoreAdapter()
    env, problem, sandboxes = await database(tmp_path, adapter, SERVER)
    # Never the sidecar, even where the sandbox has one; the file by its path in the sandbox.
    assert sandboxes.client.asked == []
    assert env == {"CONNECTIONSTRINGS__SHOP": f"Data Source=/workspace/{SQLITE_FILE}"}
    assert problem is None
    plan = adapter.migration(tmp_path)
    assert plan is not None
    assert sandboxes.runs == [(plan.up, env, "dotnet8")]


async def test_a_python_stack_gets_the_sandbox_database_where_there_is_one(
    tmp_path: Path,
) -> None:
    (tmp_path / "alembic.ini").write_text("[alembic]\n", encoding="utf-8")
    adapter = FastAPIAdapter()
    env, problem, sandboxes = await database(tmp_path, adapter, SERVER)
    assert sandboxes.client.asked == ["python312"]  # in the stack's own sandbox
    assert env == adapter.database_env(SERVER)
    assert problem is None

    # Without a database service: a SQLite file in the worktree, in SQLAlchemy's form.
    env, problem, _ = await database(tmp_path, adapter, None)
    assert env == {"DATABASE_URL": f"sqlite:///./{SQLITE_FILE}"}
    assert problem is None

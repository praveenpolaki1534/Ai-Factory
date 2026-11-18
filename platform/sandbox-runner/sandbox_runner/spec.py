"""Request models and the hardened container specification (09 SC-28, 08 §C2, §C6).

:func:`container_args` is the only place a ``docker run`` command line is built. Every flag of
the SC-28 template is here: a non-root user, a read-only root filesystem, no capabilities,
``no-new-privileges``, PID/memory/CPU limits without swap, a private IPC namespace, no network
unless the project's internal bridge is asked for, ``tini`` as PID 1, and the ``aifp.*`` labels
the reaper reconciles on. Requests can lower the resource limits, never raise them above the
settings' caps.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sandbox_runner.settings import SandboxRuntime, Settings

SANDBOX_USER = "10001:10001"
DEPENDENCY_DIR_NAMES = frozenset({"node_modules"})
_REL_PART = re.compile(r"^[A-Za-z0-9._-]+$")
_ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]{0,63}$")
_SERVICE_NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def relative_path(value: str, *, allow_dot: bool = True) -> str:
    """A normalised relative POSIX path with no ``..``, drive, backslash or odd characters."""
    if value in {"", "."}:
        if allow_dot:
            return "."
        raise ValueError("a path is required")
    if "\\" in value or value.startswith("/"):
        raise ValueError("paths are relative and use forward slashes")
    parts = [p for p in PurePosixPath(value).parts if p != "."]
    if not parts or any(p == ".." or not _REL_PART.match(p) for p in parts):
        raise ValueError("path segments may only contain letters, digits, '.', '_' and '-'")
    return "/".join(parts)


class Limits(_Model):
    cpus: float = Field(default=2.0, gt=0, le=64)
    memory_mb: int = Field(default=4096, ge=64, le=262_144)
    pids: int = Field(default=512, ge=16, le=32_768)


class CreateSandbox(_Model):
    sandbox_id: UUID
    org_id: UUID
    project_id: UUID
    run_id: UUID | None = None
    kind: Literal["task", "gate", "preview", "analysis", "import"]
    image: str = Field(min_length=1, max_length=64)
    workspace_path: str = Field(max_length=1024)
    mount_mode: Literal["rw", "ro"] = "rw"
    limits: Limits = Field(default_factory=Limits)
    network: Literal["none", "project"] = "none"
    ttl_s: int = Field(default=3600, ge=60, le=86_400)
    # Workspace directories of installed packages (only `node_modules`) that live in the
    # sandbox's memory instead of the workspace mount. Packages are read file by file, and on a
    # bind mount through a VM (Docker Desktop) that is an order of magnitude slower. What is in
    # them is gone with the sandbox; the caller installs into them first.
    dependency_dirs: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("workspace_path")
    @classmethod
    def _workspace(cls, value: str) -> str:
        return relative_path(value, allow_dot=False)

    @field_validator("dependency_dirs")
    @classmethod
    def _dependency_dirs(cls, value: list[str]) -> list[str]:
        dirs = [relative_path(v, allow_dot=False) for v in value]
        if any(d.rsplit("/", 1)[-1] not in DEPENDENCY_DIR_NAMES for d in dirs):
            raise ValueError("dependency directories are named node_modules")
        return list(dict.fromkeys(dirs))


EgressProfile = Literal["npm", "pypi", "composer", "nuget", "maven", "git-import"]


class ExecRequest(_Model):
    exec_id: UUID
    argv: list[str] = Field(min_length=1, max_length=64)
    cwd: str = "."
    env: dict[str, str] = Field(default_factory=dict)
    timeout_s: int = Field(default=300, ge=1, le=3600)
    stdin: str | None = Field(default=None, max_length=65_536)
    # Reach package registries through the allowlisting proxy, for this exec only (08 §C8).
    egress_profile: EgressProfile | None = None

    @field_validator("cwd")
    @classmethod
    def _cwd(cls, value: str) -> str:
        return relative_path(value)

    @field_validator("argv")
    @classmethod
    def _argv(cls, value: list[str]) -> list[str]:
        if any("\x00" in a or len(a) > 8192 for a in value) or not value[0].strip():
            raise ValueError("argv items must be non-empty text without NUL")
        return value


class ServiceRequest(_Model):
    service_id: UUID
    name: str
    argv: list[str] = Field(min_length=1, max_length=64)
    cwd: str = "."
    env: dict[str, str] = Field(default_factory=dict)
    # The app's own settings from its repository's example env file (placeholders such as a
    # seed admin's email): any application key, minus the runtime and network keys below.
    config_env: dict[str, str] = Field(default_factory=dict, max_length=200)
    port: int = Field(ge=1024, le=65_535)

    @field_validator("cwd")
    @classmethod
    def _cwd(cls, value: str) -> str:
        return relative_path(value)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not _SERVICE_NAME.match(value):
            raise ValueError("service names are lowercase letters, digits and '-'")
        return value


class DatabaseRequest(_Model):
    """A fresh database for the sandbox (08 §C5); idempotent on ``database_id``."""

    database_id: UUID
    engine: Literal["postgres"] = "postgres"


class ProbeRequest(_Model):
    path: str = Field(default="/", max_length=512, pattern=r"^/[A-Za-z0-9._~/%?=&-]*$")
    timeout_s: int = Field(default=3, ge=1, le=10)


def container_name(sandbox_id: UUID) -> str:
    return f"aifp-sbx-{sandbox_id}"


def network_name(project_id: UUID) -> str:
    return f"aifp-p-{project_id.hex[:12]}"


def database_container(sandbox_id: UUID) -> str:
    return f"aifp-db-{sandbox_id}"


def sandbox_network(sandbox_id: UUID) -> str:
    """The sandbox's own internal network: only it and its database are attached."""
    return f"aifp-s-{sandbox_id.hex[:20]}"


POSTGRES_USER = "app"
POSTGRES_UID = "70:70"  # the `postgres` user of the official alpine image


def database_args(
    spec: CreateSandbox, settings: Settings, *, password: str, expires_at: int
) -> list[str]:
    """``docker run`` arguments for a sandbox's PostgreSQL sidecar: never root, no capabilities,
    a read-only root with its data in memory (gone with the container), reachable only on the
    sandbox's internal network under the alias ``db``."""
    image = settings.database_images.get("postgres")
    if image is None:
        raise ValueError("no postgres image is configured")
    return [
        "run",
        "--detach",
        "--name",
        database_container(spec.sandbox_id),
        "--user",
        POSTGRES_UID,
        "--read-only",
        "--tmpfs",
        "/var/lib/postgresql/data:rw,uid=70,gid=70,mode=0700,size=1g",
        "--tmpfs",
        "/var/run/postgresql:rw,uid=70,gid=70,size=1m",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=64m",  # noqa: S108 - the sidecar's own tmpfs
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=128",
        f"--memory={settings.database_memory_mb}m",
        f"--memory-swap={settings.database_memory_mb}m",
        f"--cpus={settings.database_cpus:g}",
        "--ipc=private",
        f"--network={sandbox_network(spec.sandbox_id)}",
        "--network-alias",
        "db",
        "--restart=no",
        "--env",
        f"POSTGRES_USER={POSTGRES_USER}",
        "--env",
        f"POSTGRES_PASSWORD={password}",
        "--env",
        f"POSTGRES_DB={POSTGRES_USER}",
        "--label",
        f"aifp.org={spec.org_id}",
        "--label",
        f"aifp.project={spec.project_id}",
        "--label",
        f"aifp.sandbox={spec.sandbox_id}",
        "--label",
        "aifp.kind=database",
        "--label",
        f"aifp.expires_at={expires_at}",
        image,
    ]


# Keys that change how the runtime, the package tools or the network behave: never app config.
CONFIG_DENIED = frozenset(
    {
        "PATH", "HOME", "USER", "LOGNAME", "SHELL", "PWD", "TMPDIR", "TEMP", "TMP", "IFS",
        "ENV", "BASH_ENV", "PS4", "PROMPT_COMMAND", "NODE_OPTIONS", "NODE_PATH",
        "NODE_EXTRA_CA_CERTS", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONINSPECT", "PYTHONUSERBASE",
        "PYTHONPATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "FTP_PROXY",
        "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "PORT", "HOST", "DATABASE_URL",
    }
)  # fmt: skip
CONFIG_DENIED_PREFIXES = (
    "LD_", "DYLD_", "NPM_CONFIG_", "YARN_", "PIP_", "UV_", "GIT_", "SSL_", "DOCKER_", "AIFP_",
)  # fmt: skip


def filter_config_env(env: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """A service's settings from its repository's example env file, and the keys dropped.

    These are the project's own placeholders, not the host's environment, so any application
    key is accepted except those that steer the runtime, package tools or network
    (:data:`CONFIG_DENIED`); the platform's own values (port, host, database) always win."""
    allowed: dict[str, str] = {}
    dropped: list[str] = []
    for key, value in sorted(env.items()):
        denied = key in CONFIG_DENIED or key.startswith(CONFIG_DENIED_PREFIXES)
        if _ENV_KEY.match(key) and not denied and "\x00" not in value and len(value) <= 8192:
            allowed[key] = value
        else:
            dropped.append(key)
    return allowed, dropped


# Application settings by prefix: Laravel's ``APP_*``; ASP.NET Core's connection strings
# (``ConnectionStrings:<name>``, which .NET reads case-insensitively from the environment).
ENV_PREFIXES = ("APP_", "CONNECTIONSTRINGS__")


def filter_env(env: dict[str, str], settings: Settings) -> tuple[dict[str, str], list[str]]:
    """The env an exec may set, and the keys that were dropped (08 §C1)."""
    allowed: dict[str, str] = {}
    dropped: list[str] = []
    for key, value in sorted(env.items()):
        ok = _ENV_KEY.match(key) and (
            key in settings.sandbox_env_keys or key.startswith(ENV_PREFIXES)
        )
        if ok and "\x00" not in value and len(value) <= 8192:
            allowed[key] = value
        else:
            dropped.append(key)
    return allowed, dropped


def _mount(spec: CreateSandbox, settings: Settings) -> str:
    readonly = ",readonly" if spec.mount_mode == "ro" else ""
    if settings.workspace_volume is not None:
        return (
            f"type=volume,src={settings.workspace_volume},dst=/workspace,"
            f"volume-subpath={spec.workspace_path}{readonly}"
        )
    if settings.workspace_root is None:
        raise ValueError("no workspace root or volume is configured")
    source = (settings.workspace_root / spec.workspace_path).as_posix()
    return f"type=bind,src={source},dst=/workspace{readonly}"


def container_args(spec: CreateSandbox, settings: Settings, *, expires_at: int) -> list[str]:
    """The ``docker run`` arguments for a sandbox (after ``docker``), per 09 SC-28."""
    image = settings.sandbox_images.get(spec.image)
    if image is None:
        raise ValueError(f"unknown image {spec.image!r}")
    cpus = min(spec.limits.cpus, settings.sandbox_max_cpus)
    memory = min(spec.limits.memory_mb, settings.sandbox_max_memory_mb)
    pids = min(spec.limits.pids, settings.sandbox_max_pids)
    args = ["run", "--detach", "--name", container_name(spec.sandbox_id)]
    if settings.sandbox_runtime is SandboxRuntime.RUNSC:
        args.append("--runtime=runsc")
    args += [
        "--user",
        SANDBOX_USER,
        "--read-only",
        "--tmpfs",
        # `exec`: Docker mounts a tmpfs noexec by default, and installed packages live under
        # HOME here; a compiled module (pydantic_core, bcrypt) cannot be loaded from a noexec mount.
        "/tmp:rw,exec,nosuid,nodev,size=1g",  # noqa: S108 - the sandbox's own tmpfs
        "--mount",
        _mount(spec, settings),
    ]
    if spec.mount_mode == "rw":  # a read-only workspace cannot take the mount points
        uid, gid = SANDBOX_USER.split(":")
        for directory in spec.dependency_dirs:
            args += [
                "--tmpfs",
                f"/workspace/{directory}:rw,exec,nosuid,nodev,uid={uid},gid={gid},mode=0755,"
                f"size={settings.dependency_tmpfs_mb}m",
            ]
    args += [
        "--env",
        "HOME=/tmp/home",
        "--env",
        "TMPDIR=/tmp",
        "--workdir",
        "/workspace",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
    ]
    if settings.sandbox_apparmor:
        args.append(f"--security-opt=apparmor={settings.sandbox_apparmor}")
    args += [
        f"--pids-limit={pids}",
        f"--memory={memory}m",
        f"--memory-swap={memory}m",
        f"--cpus={cpus:g}",
        "--ulimit",
        "nofile=4096:8192",
        "--ulimit",
        "core=0",
        "--ipc=private",
        "--network=" + ("none" if spec.network == "none" else network_name(spec.project_id)),
        "--init",
        "--restart=no",
        "--stop-timeout=10",
        "--oom-score-adj=500",
        "--hostname=sandbox",
        "--label",
        f"aifp.org={spec.org_id}",
        "--label",
        f"aifp.project={spec.project_id}",
        "--label",
        f"aifp.sandbox={spec.sandbox_id}",
        "--label",
        f"aifp.kind={spec.kind}",
        "--label",
        f"aifp.expires_at={expires_at}",
        image,
        "sleep",
        "infinity",
    ]
    return args

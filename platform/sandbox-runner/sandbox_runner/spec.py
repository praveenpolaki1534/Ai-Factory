"""Request models and the hardened container specification (09 SC-28, 08 §C2, §C6).

:func:`container_args` is the only place a ``docker run`` command line is built. Every flag of
the SC-28 template is here: a non-root user, a read-only root filesystem, no capabilities,
``no-new-privileges``, PID/memory/CPU limits without swap, a private IPC namespace, no network
unless the project's internal bridge is asked for, ``tini`` as PID 1, and the ``aifp.*`` labels
the reaper reconciles on. Requests can lower the resource limits, never raise them above the
settings' caps.
"""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from sandbox_runner.settings import SandboxRuntime, Settings

SANDBOX_USER = "10001:10001"
# Node's packages and PHP's (Composer): both are many small files read one by one.
DEPENDENCY_DIR_NAMES = frozenset({"node_modules", "vendor"})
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
    # Workspace directories of installed packages (`node_modules`, `vendor`) that live in the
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
            names = " or ".join(sorted(DEPENDENCY_DIR_NAMES))
            raise ValueError(f"dependency directories are named {names}")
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


class SnapshotRequest(_Model):
    """The rows of one of the sandbox's databases, read-only (15 §5.6, §5.8)."""

    max_rows: int = Field(default=1000, ge=1, le=10_000)  # per table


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


# Package download caches (``dependency_cache_prefix``). The volume is mounted here, and each
# package tool is told to keep its downloads in its own directory of it. The variables are the
# container's, so every command sees them; an exec cannot override them (``PIP_`` and the npm
# settings are not in the exec allowlist, :func:`filter_env`).
CACHE_DIR = "/cache"
CACHE_ENV = {
    "PIP_CACHE_DIR": f"{CACHE_DIR}/pip",
    "npm_config_cache": f"{CACHE_DIR}/npm",
    "COMPOSER_CACHE_DIR": f"{CACHE_DIR}/composer",
}
# The kinds of sandbox that install a project's dependencies. An import sandbox only clones.
CACHE_KINDS = frozenset({"task", "gate", "preview"})


def cache_volume(spec: CreateSandbox, settings: Settings) -> str | None:
    """The organisation's dependency cache volume for this sandbox; None when it gets none.

    One volume per organisation, never shared with another (multi-tenancy, 09 SC-28): what a
    sandbox writes there is read by the installs of the same organisation's later sandboxes,
    and no one else's. A read-only sandbox does not install and gets none."""
    if not settings.dependency_cache_prefix or spec.mount_mode == "ro":
        return None
    if spec.kind not in CACHE_KINDS:
        return None
    return f"{settings.dependency_cache_prefix}{spec.org_id.hex}"


def cache_init_args(
    spec: CreateSandbox, settings: Settings, volume: str, *, name: str, expires_at: int
) -> list[str]:
    """``docker run`` arguments that hand a cache volume's root to the sandbox user.

    Docker creates a new volume's root directory owned by root, where the sandbox user (never
    root) cannot write. This one-off container runs ``chown`` on that directory and nothing
    else: the sandbox's own trusted image, the ``CHOWN`` capability alone, no network, a
    read-only root, removed when it ends. No project code runs in it."""
    image = settings.sandbox_images.get(spec.image)
    if image is None:
        raise ValueError(f"unknown image {spec.image!r}")
    args = ["run", "--rm", "--name", name]
    if settings.sandbox_runtime is SandboxRuntime.RUNSC:
        args.append("--runtime=runsc")
    return [
        *args,
        "--user",
        "0:0",
        "--read-only",
        "--mount",
        f"type=volume,src={volume},dst={CACHE_DIR}",
        "--cap-drop=ALL",
        "--cap-add=CHOWN",
        "--security-opt=no-new-privileges:true",
        "--network=none",
        "--pids-limit=16",
        "--memory=64m",
        "--label",
        f"aifp.org={spec.org_id}",
        "--label",
        f"aifp.sandbox={spec.sandbox_id}",
        "--label",
        "aifp.kind=cache-init",
        "--label",
        f"aifp.expires_at={expires_at}",
        "--entrypoint",
        "chown",
        image,
        SANDBOX_USER,
        CACHE_DIR,
    ]


def container_args(
    spec: CreateSandbox, settings: Settings, *, expires_at: int, cache: str | None = None
) -> list[str]:
    """The ``docker run`` arguments for a sandbox (after ``docker``), per 09 SC-28. ``cache``
    is the organisation's dependency cache volume (:func:`cache_volume`), when it is ready."""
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
    if cache is not None:
        args += ["--mount", f"type=volume,src={cache},dst={CACHE_DIR}"]
        for key, value in CACHE_ENV.items():
            args += ["--env", f"{key}={value}"]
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


class BrowsePage(_Model):
    key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._:-]+$")
    path: str = Field(max_length=300, pattern=r"^/[A-Za-z0-9._~/%?=&-]*$")


class BrowseRequest(_Model):
    """Screenshots of pages a sandbox's own service serves (P6 UI slice 2): a browser in a
    companion container that shares the sandbox's network namespace, so it reaches the service on
    ``127.0.0.1`` and nothing the sandbox could not reach. The script is the runner's; the worker
    names only the port, the pages and where the pictures go in the workspace."""

    browse_id: UUID
    port: int = Field(ge=1024, le=65535)
    pages: list[BrowsePage] = Field(min_length=1, max_length=30)
    out_dir: str
    timeout_s: int = Field(default=180, ge=10, le=600)

    @field_validator("out_dir")
    @classmethod
    def _out_dir(cls, value: str) -> str:
        return relative_path(value, allow_dot=False)


# Run in the companion: python3 -c BROWSE_SCRIPT <port> <out_dir> <pages json>. Every page in a new
# tab of one browser, a 1280x800 viewport, the whole page captured once the network is idle.
BROWSE_SCRIPT = r"""
import json, sys
from playwright.sync_api import sync_playwright
port, out, pages = int(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
# What a page shows, measured: its main elements with their box and computed style, so that
# whoever rebuilds the page can match it without seeing the picture.
OUTLINE = '''() => {
  const pick = "header,nav,main,footer,h1,h2,form,label,input,select,textarea,button,a";
  const style = (el) => {
    const s = getComputedStyle(el);
    return {color: s.color, background: s.backgroundColor, font: s.fontFamily,
            size: s.fontSize, weight: s.fontWeight, radius: s.borderRadius};
  };
  const out = [{tag: "body", text: "", rect: null, style: style(document.body)}];
  for (const el of document.querySelectorAll(pick)) {
    if (out.length >= 80) break;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    out.push({tag: el.tagName.toLowerCase(),
              text: ((el.innerText || el.value || "") + "").trim().slice(0, 60),
              rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)],
              style: style(el)});
  }
  return out;
}'''
base = "http://127.0.0.1:%d" % port
results = []
with sync_playwright() as p:
    browser = p.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
    context = browser.new_context(viewport={"width": 1280, "height": 800})
    for n, spec in enumerate(pages):
        page = context.new_page()
        errors = []
        def console(m, e=errors):
            if m.type == "error":
                e.append(m.text[:300])
        page.on("console", console)
        entry = {"key": spec["key"], "path": spec["path"]}
        try:
            response = page.goto(base + spec["path"], wait_until="networkidle", timeout=20000)
            entry["status"] = response.status if response else None
            entry["title"] = page.title()[:200]
            name = "%04d.png" % n
            page.screenshot(path=out + "/" + name, full_page=True)
            entry["file"] = name
            entry["outline"] = page.evaluate(OUTLINE)
        except Exception as exc:
            entry["error"] = (type(exc).__name__ + ": " + str(exc))[:300]
        entry["console_errors"] = errors[:20]
        results.append(entry)
        page.close()
    browser.close()
with open(out + "/results.json", "w", encoding="utf-8") as f:
    json.dump(results, f)
"""


def browse_container(browse_id: UUID) -> str:
    return f"aifp-browse-{browse_id}"


def browse_args(
    spec: CreateSandbox,
    settings: Settings,
    request: BrowseRequest,
    sandbox: str,
    *,
    expires_at: int,
) -> list[str]:
    """``docker run`` arguments for a sandbox's browser companion taking screenshots."""
    pages = json.dumps([p.model_dump() for p in request.pages], separators=(",", ":"))
    return companion_args(
        spec,
        settings,
        sandbox,
        name=browse_container(request.browse_id),
        expires_at=expires_at,
        command=["python3", "-c", BROWSE_SCRIPT, str(request.port), request.out_dir, pages],
    )


def companion_args(
    spec: CreateSandbox,
    settings: Settings,
    sandbox: str,
    *,
    name: str,
    expires_at: int,
    command: list[str],
    env: dict[str, str] | None = None,
) -> list[str]:
    """``docker run`` arguments for a browser companion of a sandbox: the sandbox's network
    namespace and workspace mount, never root, no capabilities, a read-only root, removed when it
    ends. ``command`` runs in the runner's Playwright image."""
    image = settings.sandbox_images.get("playwright")
    if image is None:
        raise ValueError("no playwright image is configured")
    extra: list[str] = []
    for key, value in (env or {}).items():
        if not _ENV_KEY.match(key):
            raise ValueError(f"invalid environment variable name {key!r}")
        extra += ["--env", f"{key}={value}"]
    return [
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        f"container:{sandbox}",
        "--user",
        SANDBOX_USER,
        "--read-only",
        "--tmpfs",
        "/tmp:rw,exec,nosuid,nodev,size=512m",  # noqa: S108 - the companion's own tmpfs
        "--mount",
        _mount(spec, settings),
        "--env",
        "HOME=/tmp/home",
        *extra,
        "--workdir",
        "/workspace",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--pids-limit=256",
        f"--memory={settings.browse_memory_mb}m",
        f"--memory-swap={settings.browse_memory_mb}m",
        "--cpus=1",
        "--shm-size=256m",
        "--label",
        f"aifp.org={spec.org_id}",
        "--label",
        f"aifp.project={spec.project_id}",
        "--label",
        f"aifp.sandbox={spec.sandbox_id}",
        "--label",
        "aifp.kind=browse",
        # The reaper removes an unknown container once this has passed, and only then: without
        # it the companion counted as expired and was killed in the middle of its pictures.
        "--label",
        f"aifp.expires_at={expires_at}",
        image,
        *command,
    ]

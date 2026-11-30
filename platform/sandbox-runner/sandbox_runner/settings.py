"""sandbox-runner settings (docs/AI_FACTORY/12 §8). Env-only, prefixed ``AIFP_``."""

from __future__ import annotations

import re
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    CI = "ci"
    STAGING = "staging"
    PRODUCTION = "production"


class SandboxRuntime(StrEnum):
    RUNC = "runc"  # reduced isolation: local/ci only
    RUNSC = "runsc"  # gVisor (ADR-005)


DEFAULT_IMAGES = {
    "python312": "aifp/sbx-python312:latest",
    "node22": "aifp/sbx-node22:latest",
    "php83": "aifp/sbx-php83:latest",  # Laravel (10 E7.8)
    "dotnet8": "aifp/sbx-dotnet8:latest",  # ASP.NET Core (10 E7.8)
    "jdk21": "aifp/sbx-jdk21:latest",  # Spring Boot with Maven (P5 slice 12)
    # Screenshots of a sandbox's pages, in a companion that shares its network (P6 UI slice 2).
    "playwright": "aifp/sbx-playwright:latest",
    # Untrusted PDF, DOCX and XLSX documents are parsed here (09 SC-26, P10 slice 15).
    "parser": "aifp/parser:latest",
    # Semgrep and gitleaks for the `security` gate (G-21); used only when the backend names it
    # (AIFP_SECURITY_SCANNER_IMAGE=scanners).
    "scanners": "aifp/sbx-scanners:latest",
}
DEFAULT_ENV_KEYS = (
    # ASP.NET Core's environment (its connection strings pass by prefix, see filter_env).
    "ASPNETCORE_ENVIRONMENT",
    "CI",
    "DATABASE_URL",
    # Laravel reads its database from these (its APP_* settings pass by prefix, see filter_env).
    "DB_CONNECTION",
    "DB_DATABASE",
    "DB_URL",
    "DOTNET_ENVIRONMENT",
    # Flask's debug switch and Flask-SQLAlchemy's database (P5 slice 11).
    "FLASK_DEBUG",
    "HOST",
    "LANG",
    "LC_ALL",
    "NODE_ENV",
    "PORT",
    "PYTHONDONTWRITEBYTECODE",
    "PYTHONPATH",
    "PYTHONUNBUFFERED",
    # Spring Boot binds these to spring.datasource.* over the application's own settings.
    "SPRING_DATASOURCE_PASSWORD",
    "SPRING_DATASOURCE_URL",
    "SPRING_DATASOURCE_USERNAME",
    "SQLALCHEMY_DATABASE_URI",
    "TZ",
    # A preview's frontend learns its backend's address here: the preview's own origin, where
    # the gateway serves the backend at /api. A public URL, never a secret.
    "VITE_API_URL",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AIFP_", case_sensitive=False, extra="ignore", frozen=True
    )

    env: Environment = Environment.LOCAL
    sandbox_runtime: SandboxRuntime = SandboxRuntime.RUNSC
    # "<key id>:<secret>[,<key id>:<secret>]" (09 SC-18). Without keys every /v1 request is 401.
    sandbox_runner_keys: SecretStr | None = None
    # Where project workspaces live on the sandbox host: a directory (bind mounts) or a Docker
    # volume (volume-subpath mounts, 09 SC-28). Exactly one is needed to create sandboxes.
    workspace_root: Path | None = None
    workspace_volume: str | None = None
    # image key -> image reference. Production pins digests (08 §C4); requests name the key.
    sandbox_images: dict[str, str] = Field(default_factory=lambda: dict(DEFAULT_IMAGES))
    # Env keys an exec may set (08 §C1), plus any key starting with APP_.
    sandbox_env_keys: tuple[str, ...] = DEFAULT_ENV_KEYS
    # Caps a request can lower but never raise (00 §3.5, 09 SC-28).
    sandbox_max_cpus: float = 2.0
    sandbox_max_memory_mb: int = 4096
    sandbox_max_pids: int = 512
    sandbox_max_per_host: int = 12  # the hard ceiling of live sandboxes on this host
    # Admission (the capacity the host can run without thrashing): at most this many sandboxes
    # live at once, at most ``sandbox_max_per_host``. A create beyond it waits in line (first
    # asked, first admitted) up to ``sandbox_admission_wait_s``, then answers 429 and keeps its
    # place for the caller's next try. Unset: the engine's memory divided by
    # ``sandbox_memory_budget_mb`` (a sandbox with its database sidecar and installs), or 10 when
    # the memory cannot be read.
    sandbox_max_active: int | None = Field(default=None, ge=1, le=1000)
    sandbox_memory_budget_mb: int = Field(default=1536, ge=256)
    sandbox_admission_wait_s: float = Field(default=20.0, ge=0, le=300)
    sandbox_max_ttl_s: int = 4 * 3600
    sandbox_max_execs: int = 4  # concurrent execs per sandbox (08 §C6)
    # The size cap of each dependency directory a sandbox keeps in memory (`dependency_dirs`).
    dependency_tmpfs_mb: int = 2048
    # Package download caches (pip, npm, Composer) kept between sandboxes in one Docker volume
    # per organisation, named this prefix plus the organisation's id; empty turns them off.
    # Installs still resolve and download through the egress proxy; what an earlier install of
    # the same organisation downloaded is read from the cache instead of fetched again.
    dependency_cache_prefix: str = "aifp-cache-"
    sandbox_apparmor: str | None = None  # e.g. "docker-default" on Ubuntu hosts with runc
    # Egress (08 §C8, 09 SC-32): the internal network the allowlisting proxy listens on, and the
    # proxy URLs sandboxes get for one exec. Without a network, execs cannot ask for egress.
    egress_network: str | None = None
    egress_proxy_url: str = "http://egress-proxy:3128"
    egress_git_proxy_url: str = "http://egress-proxy:3129"
    # The proxy's design port: *.figma.com only, for the companion that opens a person's public
    # Figma prototype (sandbox_runner.design).
    design_proxy_url: str = "http://egress-proxy:3130"
    # Database sidecars (08 §C5): engine -> image reference, and their fixed limits.
    database_images: dict[str, str] = Field(
        default_factory=lambda: {"postgres": "postgres:16-alpine"}
    )
    database_memory_mb: int = 512
    # A browser companion taking screenshots of a sandbox's service (P6 UI slice 2).
    browse_memory_mb: int = 1024
    # Figma's prototype viewer, drawn with a software GPU, needs more than a page of the app.
    design_memory_mb: int = 2048
    database_cpus: float = 0.5
    # How long a new database sidecar may take to answer. A loaded host (ten builds at once)
    # took more than a minute to start PostgreSQL containers.
    database_ready_s: int = 180
    docker_bin: str = "docker"
    # Previews (08 §D3): the gateway's container, attached to a preview sandbox's network so it
    # can reach the application, and the key the gateway signs its route lookups with. Without
    # the secret ``/internal/routes`` answers 401; without the container the gateway must
    # already be able to reach sandbox containers by name.
    preview_gateway_container: str | None = None
    sandbox_runner_hmac_secret: SecretStr | None = None
    # This runner's name on its Docker engine, the same across its restarts (P10 slice 14). Its
    # containers are labelled with it and with the process's own boot id, so a restarted runner
    # removes what its previous process left running (the worker opened new sandboxes when it
    # found those lost). Unset: no label, and only expired or stopped containers are reaped, so
    # runners sharing an engine (a laptop's live stack and its tests) never remove each other's.
    sandbox_runner_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")] | None = None

    @field_validator("sandbox_max_active", "sandbox_runner_id", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # deploy/.env.example lists these unset (`AIFP_SANDBOX_MAX_ACTIVE=`): an empty value is
        # "not set", not a number or a name that fails to parse and stops the runner.
        return None if isinstance(value, str) and value.strip() == "" else value

    @model_validator(mode="after")
    def _runc_only_in_dev(self) -> Settings:
        # 12 §2: `runc` is allowed only in local/ci; staging and production require gVisor.
        if self.sandbox_runtime is SandboxRuntime.RUNC and self.env not in {
            Environment.LOCAL,
            Environment.CI,
        }:
            msg = f"AIFP_SANDBOX_RUNTIME=runc is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        if self.workspace_root is not None and self.workspace_volume is not None:
            msg = "set AIFP_WORKSPACE_ROOT or AIFP_WORKSPACE_VOLUME, not both"
            raise ValueError(msg)
        prefix = self.dependency_cache_prefix
        if prefix and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", prefix):
            msg = "AIFP_DEPENDENCY_CACHE_PREFIX must start a Docker volume name"
            raise ValueError(msg)
        return self

    def keys(self) -> dict[str, str]:
        if self.sandbox_runner_keys is None:
            return {}
        found: dict[str, str] = {}
        for item in self.sandbox_runner_keys.get_secret_value().split(","):
            key_id, _, secret = item.strip().partition(":")
            if key_id and len(secret) >= 32:
                found[key_id] = secret
        return found

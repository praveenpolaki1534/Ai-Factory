"""Platform settings (docs/AI_FACTORY/12 §8).

Configuration is env-only and prefixed ``AIFP_`` (03 §13). Every secret field also accepts a
``AIFP_<NAME>_FILE`` variant that points at a file (Docker secrets); setting both is an error.
Only keys that code actually reads are declared here; ``platform/deploy/.env.example`` must list
every one of them (checked in CI).
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    SettingsError,
)

ENV_PREFIX = "AIFP_"
FILE_SUFFIX = "_FILE"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Environment(StrEnum):
    LOCAL = "local"
    CI = "ci"
    STAGING = "staging"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    JSON = "json"
    CONSOLE = "console"


class ObjectStoreKind(StrEnum):
    LOCAL = "local"
    S3 = "s3"


class MailBackend(StrEnum):
    CONSOLE = "console"
    SMTP = "smtp"
    DISABLED = "disabled"


class SmtpSecurity(StrEnum):
    STARTTLS = "starttls"
    TLS = "tls"
    NONE = "none"


def _is_secret(field: FieldInfo) -> bool:
    annotation = field.annotation
    if annotation is SecretStr:
        return True
    return SecretStr in getattr(annotation, "__args__", ())


def env_key(field_name: str) -> str:
    return f"{ENV_PREFIX}{field_name.upper()}"


class FileVariantSettingsSource(PydanticBaseSettingsSource):
    """Resolve secret fields from ``AIFP_<NAME>_FILE`` paths."""

    def __init__(self, settings_cls: type[BaseSettings], environ: Mapping[str, str]) -> None:
        super().__init__(settings_cls)
        self._environ = environ

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        # Not used: __call__ resolves all fields at once.
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        values: dict[str, Any] = {}
        for name, field in self.settings_cls.model_fields.items():
            if not _is_secret(field):
                continue
            file_key = env_key(name) + FILE_SUFFIX
            path = self._environ.get(file_key)
            if path is None:
                continue
            if env_key(name) in self._environ:
                msg = f"Both {env_key(name)} and {file_key} are set; use only one"
                raise SettingsError(msg)
            values[name] = Path(path).read_text(encoding="utf-8").strip()
        return values


class Settings(BaseSettings):
    """Settings for the ``api`` process (and, from P1, the ``worker``)."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        case_sensitive=False,
        extra="ignore",
        frozen=True,
    )

    env: Environment = Environment.LOCAL
    log_level: LogLevel = "INFO"
    log_format: LogFormat = LogFormat.JSON

    # aifp_app role, RLS enforced (05 §2). Required by the api; unused by `migrate`.
    database_url: SecretStr | None = None
    # aifp_owner role; read only by Alembic (least privilege, 12 §9).
    database_migration_url: SecretStr | None = None
    db_pool_size: int = Field(default=10, ge=1, le=200)
    db_max_overflow: int = Field(default=5, ge=0, le=200)

    # --- auth (09 SC-01..SC-05, 13 §1.2) ---
    # Key for CSRF tokens (HMAC over the session id). Required by the api.
    session_secret: SecretStr | None = None
    # Public origin of the SPA; unsafe requests must come from it (SC-04 Origin/Referer check).
    app_base_url: str = "http://localhost:5173"
    # Secure cookies (`__Host-` prefix). May be false only in local/ci (plain http://localhost).
    cookie_secure: bool = True
    session_idle_timeout_min: int = Field(default=480, ge=5, le=7 * 24 * 60)
    session_absolute_timeout_h: int = Field(default=168, ge=1, le=24 * 90)
    # Open self-service registration (13 §2.1). Invite-based sign-up arrives with invitations.
    allow_signup: bool = False
    rate_limit_login_per_min: int = Field(default=10, ge=1, le=10_000)

    # --- workspaces (03 §9, 08 §A15, 09 SC-11) ---
    # Git workspaces: {root}/{org_id}/{project_id}/{repo,worktrees}. Worker and sandbox-runner only.
    workspace_root: str = "/srv/aifp/workspaces"
    # Where gates (and later exec tools) run commands (08 Part C):
    # none = gates report not_run; runner = the hardened sandbox-runner (AIFP_SANDBOX_RUNNER_URL);
    # local = plain subprocesses in the worktree, for development and CI only (never production).
    sandbox_backend: Literal["none", "local", "runner"] = "none"
    # Where PDF, DOCX and XLSX are parsed (09 SC-26): process = a limited child process of the
    # worker; sandbox = the aifp/parser image through the sandbox-runner (needs
    # AIFP_SANDBOX_BACKEND=runner), with no network and never root (P10 slice 15).
    document_parser: Literal["process", "sandbox"] = "process"
    # Whether the api may read project repositories for the file endpoints (13 §2.15).
    # local = it reads AIFP_WORKSPACE_ROOT itself (development and CI only); worker = a worker
    # reads for it (the production topology gives the api no workspace volume, 12 §3);
    # none = the routes are not served; auto = local in development and CI, worker elsewhere.
    api_workspace_access: Literal["auto", "none", "local", "worker"] = "auto"
    sandbox_runner_url: str | None = None
    # "<key id>:<secret of 32+ characters>": signs every request to the runner (09 SC-18).
    sandbox_runner_key: SecretStr | None = None
    sandbox_image: str = "python312"  # the runner's image key for gate and task sandboxes

    # --- preview (08 Part D, 09 SC-35) ---
    # Ed25519 seed (32 bytes, base64) that signs preview exchange tokens. Without it the
    # exchange-URL endpoint is not served. `python -m aifp.preview.tokens` prints a new pair.
    preview_signing_key: SecretStr | None = None
    # The registrable domain previews are served from, with its port in development (ADR-006).
    preview_domain: str = "preview.localhost:8200"
    preview_token_ttl_s: int = Field(default=300, ge=30, le=900)
    # The key the preview gateway signs its route lookups with (the worker/runner request
    # scheme, 09 SC-18). The api answers those lookups only in local and ci, where there is no
    # sandbox-runner to ask; elsewhere the gateway asks the runner (12 §4).
    sandbox_runner_hmac_secret: SecretStr | None = None
    # True when the runner has the allowlisting egress proxy (08 §C8): the install gate runs.
    sandbox_egress: bool = False
    # SC-21 (09 §7.6, P8 slice 3): an organisation's sandboxes running at once; an open beyond it
    # waits up to sandbox_quota_wait_s for one to close.
    # 12: one checkpoint alone opens the backend's, the frontend's and a database sandbox.
    org_max_concurrent_sandboxes: int = Field(default=12, ge=1, le=1000)
    # P8: task attempts start only while the sandbox host has room for them: its live sandboxes
    # stay below its capacity (the runner's /v1/health) less this many sandboxes kept for
    # checkpoint gates and previews, which unblock whole builds, across every organization
    # (and the running attempts below the capacity; aifp.sandbox.health).
    sandbox_reserved_slots: int = Field(default=4, ge=0, le=1000)
    sandbox_quota_wait_s: int = Field(default=600, ge=1, le=86_400)
    # The axe-core impacts that fail the `accessibility` gate where it may block (a test run that
    # asks for it; at a build's checkpoints the browser audit only warns). [] = never blocks.
    gate_accessibility_blocking: list[Literal["critical", "serious", "moderate", "minor"]] = [
        "critical"
    ]
    # G-21: the sandbox-runner's image key of the pinned scanners (Semgrep and gitleaks,
    # platform/sandbox-images/scanners; `scanners` in the runner's default image map). Empty =
    # the `security` gate does not run them. Set it once the image is built on the sandbox host;
    # a host that does not list the image leaves them "not run" with the reason.
    security_scanner_image: str = Field(default="", max_length=64)

    # --- nightly golden build (aifp.orchestrator.golden) ---
    # A small fixed project built end to end every night from the fastapi-react kit, so a broken
    # platform or kit is found by the platform, not by a client. Off by default: it spends model
    # tokens of the organization it runs in. The hour is the worker's local time; the
    # organization is its slug or id. `python -m aifp.manage golden-build` runs it once.
    golden_build_enabled: bool = False
    golden_build_hour: int = Field(default=2, ge=0, le=23)
    golden_build_organization: str | None = None

    # --- Git import (09 SC-29, SC-30; P5) ---
    # Hosts a repository may be cloned from; the egress proxy's git port must allow the same.
    git_allowed_hosts: list[str] = ["github.com", "gitlab.com", "bitbucket.org"]
    git_clone_depth: int = Field(default=50, ge=1, le=100_000)
    git_clone_timeout_s: int = Field(default=600, ge=30, le=3600)
    git_max_repo_mb: int = Field(default=2048, ge=1, le=20_480)

    # --- object store (ADR-014, 12 §8) ---
    object_store: ObjectStoreKind = ObjectStoreKind.LOCAL
    object_store_local_root: str = "/srv/aifp/objects"
    s3_endpoint: str | None = None
    # Browser-reachable endpoint for presigned download URLs when it differs from s3_endpoint
    # (dev: http://localhost:9000 while the api reaches MinIO as http://minio:9000).
    s3_public_endpoint: str | None = None
    s3_region: str = "us-east-1"
    s3_bucket: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    signed_url_ttl_s: int = Field(default=900, ge=30, le=24 * 3600)

    # --- uploads (13 §1.9-1.10, 09 SC-21/SC-24) ---
    upload_max_mb: int = Field(default=50, ge=1, le=1024)
    archive_max_mb: int = Field(default=200, ge=1, le=4096)
    archive_max_uncompressed_mb: int = Field(default=2048, ge=1, le=65536)
    archive_max_entries: int = Field(default=50_000, ge=1, le=1_000_000)
    archive_max_ratio: int = Field(default=100, ge=2, le=10_000)
    project_documents_quota_gb: int = Field(default=2, ge=1, le=1024)
    org_storage_quota_gb: int = Field(default=5, ge=1, le=10_240)
    # SC-21 run quotas (09 §7.6, FR-SEC-12): runs a person starts; the platform's own are exempt.
    org_max_concurrent_runs: int = Field(default=3, ge=1, le=1000)
    project_run_starts_per_hour: int = Field(default=30, ge=1, le=10_000)
    rate_limit_uploads_per_hour: int = Field(default=200, ge=1, le=100_000)

    # --- worker and job queue (03 §5, 05 §4.9, 08 §A7) ---
    # 09 SC-43: audit entries are kept this long, then exported to the object store and removed.
    audit_retention_days: int = Field(default=365, ge=30, le=3650)
    # aifp_system role (BYPASSRLS, 05 §2): job claim/lease/reap only; small separate pool.
    database_system_url: SecretStr | None = None
    # Job slots of the jobs in no lane: agent attempts, checkpoint gates and the rest. The real
    # bounds on agent work are the parallel-task limits below and the sandbox host's capacity;
    # five builds at once need about 8 attempts and 5 checkpoint gates.
    worker_concurrency: int = Field(default=16, ge=1, le=256)
    # Lanes of their own (aifp.jobs.worker.Lane), never taken by agent or gate jobs and never
    # taking theirs: the run orchestrators (one per active run, mostly idle) and the short jobs
    # that unblock a run or a person (planning, triage, scope, classification, indexing).
    worker_orchestrator_slots: int = Field(default=32, ge=1, le=1024)
    worker_control_slots: int = Field(default=6, ge=0, le=64)
    # Task attempts a run may have running at once (08 §A6.2), and across the organization.
    # Each attempt can hold a Python and a Node sandbox: size this to the sandbox host's memory.
    run_max_parallel_tasks: int = Field(default=4, ge=1, le=32)
    org_max_parallel_tasks: int = Field(default=8, ge=1, le=128)
    # Extra job slots only for work a person is waiting on (the api's file reads): they are
    # never taken by agent, gate or ingestion jobs. 0 = such jobs share the ordinary slots.
    worker_express_slots: int = Field(default=2, ge=0, le=32)
    job_lease_s: int = Field(default=60, ge=5, le=3600)
    heartbeat_s: int = Field(default=15, ge=1, le=600)
    # A stopping worker (SIGTERM, Ctrl+C, Ctrl+Break) claims nothing more and lets its running
    # jobs finish for this long; then it hands the rest back to the queue at once (no reaper
    # wait, no delivery counted) and closes their sandboxes. A second signal skips the wait.
    worker_drain_timeout_s: int = Field(default=120, ge=0, le=3600)
    # Infrastructure trouble (a sandbox host that is busy, unreachable or restarted; a provider
    # outage) never counts: a task attempt or a job it ends comes back after 30 s, doubling to
    # 5 minutes. Only this long of it in a row fails the task (infra_exhausted) or kills the job.
    infra_give_up_s: int = Field(default=3600, ge=60, le=86_400)
    # npm installs of the stacks verified to build without them run with lifecycle scripts
    # disabled (`--ignore-scripts`, then `npm rebuild` of the packages known to need theirs):
    # a package's install script is code from the registry that runs with the install's
    # network. False returns those stacks to plain `npm ci` / `npm install`.
    npm_ignore_scripts: bool = True

    # --- plan approval (08 §A12, aifp.orchestrator.approvals) ---
    # A build run's plan is held for approval, like a feature run's, when its estimate's upper
    # figure (p75, USD) is above this. 0 turns it off. An explicit require_plan_approval in the
    # project or organization settings, or /execute's skip_plan_approval, still decides first.
    plan_approval_build_usd: float = Field(default=15.0, ge=0, le=1_000_000)

    # --- signing in to project-management tools (17 §6, E7) ---
    # OAuth apps the organization registered with each tool, with the redirect URI
    # <app_base_url>/api/v1/integrations/oauth/callback. The api needs only the client id (to
    # send the person to the tool); only the worker uses the secret (to exchange the code and
    # refresh tokens). A tool without one is connected with a token as before.
    oauth_jira_client_id: str | None = None
    oauth_jira_client_secret: SecretStr | None = None
    oauth_azure_devops_client_id: str | None = None
    oauth_azure_devops_client_secret: SecretStr | None = None
    oauth_linear_client_id: str | None = None
    oauth_linear_client_secret: SecretStr | None = None
    oauth_github_client_id: str | None = None
    oauth_github_client_secret: SecretStr | None = None
    # Figma (not a work-item tool): an organization signs in so the agents that build screens can
    # open the Figma designs a project names as its references (design.view). A private Figma
    # OAuth app (figma.com/developers/apps, scopes file_content:read and current_user:read)
    # with the redirect URL above serves everyone in the Figma team that created it.
    oauth_figma_client_id: str | None = None
    oauth_figma_client_secret: SecretStr | None = None
    # The GitHub App (E14): installed by an organization, it reaches that organization's
    # projects as the app. Its Callback URL is
    # <app_base_url>/api/v1/integrations/github-app/callback, with 'Request user authorization
    # (OAuth) during installation' (GitHub then disables the Setup URL). The api needs the slug
    # and client id; only the worker needs the id, the client secret and the private key.
    github_app_id: int | None = None
    github_app_slug: str | None = None
    github_app_client_id: str | None = None
    github_app_client_secret: SecretStr | None = None
    github_app_private_key: SecretStr | None = None
    # Trello has no OAuth 2 app: its sign-in page hands a token to the browser for this API key.
    trello_api_key: str | None = None
    # How often a bound project's items are pulled without being asked (E8); 0 turns it off.
    integration_pull_interval_min: int = Field(default=30, ge=0, le=1440)

    # --- web research for transformation dossiers (18 §2 decision 8) ---
    # Off unless a provider and its key are set. Only the worker calls it, with the query text
    # alone; a dossier written without it marks every market claim an assumption.
    # ``duckduckgo`` needs no key: it reads DuckDuckGo's public HTML results page, which is
    # free but not an API with a service promise (results may be refused or change shape).
    research_provider: Literal["none", "brave", "tavily", "duckduckgo"] = "none"
    research_api_key: SecretStr | None = None

    # --- sealed credentials (09 SC-14/SC-17, 12 §8-9) ---
    # RSA-3072+ KEK. The api reads only the public key (seal); only the worker reads private keys
    # (unseal). PEM text, or a path via the *_FILE variant (Docker secrets).
    master_public_key: SecretStr | None = None
    master_key: SecretStr | None = None
    master_key_id: int = Field(default=1, ge=1, le=1_000_000)
    # Previous private key (generation master_key_id - 1) while the re-wrap job runs (SC-17).
    master_key_previous: SecretStr | None = None
    # Self-hosted model endpoints on private addresses (Ollama, vLLM): opt-in, audited (SC-42).
    allow_private_provider_urls: bool = False
    # Plugin tool endpoints on private addresses (a self-hosted platform calling its own services;
    # FR-PLG-03): off by default, so a plugin cannot reach the platform's own network.
    allow_private_plugin_urls: bool = False
    # Project-management tools on private addresses (a self-hosted Jira Data Center or Azure
    # DevOps Server; 17 §6, E11): off by default, audited per connection when on.
    allow_private_integration_urls: bool = False

    # --- agent backend (aifp.agents.session) ---
    # Where task attempts get their model turns. api: the LLM gateway with the organization's
    # provider key, billed per token. claude_session: one Claude Code session per attempt,
    # billed to the account the `claude` CLI is signed in with on the worker (a Max plan's
    # included usage). Planning, triage and extraction answer from the session too.
    agent_backend: Literal["api", "claude_session"] = "api"
    # The session's model (a CLI alias or model id). Unset: the account's default.
    claude_session_model: str | None = None
    # A token from `claude setup-token`, for a worker without an interactive `claude login`.
    claude_session_token: SecretStr | None = None

    # --- email (FR-IAM-02/05, 02 §11: console mailer in dev) ---
    # console: .eml files in mail_outbox_dir (local/ci only); smtp: deliver; disabled: no mail.
    # Unset: console in local/ci, disabled elsewhere (see `effective_mail_backend`).
    mail_backend: MailBackend | None = None
    mail_from: str = "AI Factory <no-reply@localhost>"
    mail_outbox_dir: str = str(Path(tempfile.gettempdir()) / "aifp-mail-outbox")
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: SmtpSecurity = SmtpSecurity.STARTTLS

    @property
    def preview_scheme(self) -> str:
        """``http`` for a development domain on localhost, ``https`` anywhere else."""
        host = self.preview_domain.rsplit(":", 1)[0] if ":" in self.preview_domain else ""
        name = host or self.preview_domain
        return "http" if name == "localhost" or name.endswith(".localhost") else "https"

    @property
    def api_serves_preview_routes(self) -> bool:
        return self.is_dev_like and self.sandbox_runner_hmac_secret is not None

    @property
    def api_workspace_mode(self) -> Literal["none", "local", "worker"]:
        """How the file endpoints reach the repositories: the api reads them itself, a worker
        reads them for it, or the endpoints are not served."""
        if self.api_workspace_access == "auto":
            return "local" if self.env in {Environment.LOCAL, Environment.CI} else "worker"
        return self.api_workspace_access

    @property
    def api_reads_workspaces(self) -> bool:
        return self.api_workspace_mode == "local"

    @field_validator(
        "oauth_jira_client_id",
        "oauth_jira_client_secret",
        "oauth_azure_devops_client_id",
        "oauth_azure_devops_client_secret",
        "oauth_linear_client_id",
        "oauth_linear_client_secret",
        "oauth_github_client_id",
        "oauth_github_client_secret",
        "oauth_figma_client_id",
        "oauth_figma_client_secret",
        "trello_api_key",
        "github_app_id",
        "github_app_slug",
        "github_app_client_id",
        "github_app_client_secret",
        "github_app_private_key",
        mode="before",
    )
    @classmethod
    def _empty_is_unset(cls, value: Any) -> Any:
        """An empty value, as ``.env.example`` lists these, is the setting left out (E14)."""
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _api_workspace_access(self) -> Settings:
        # The api is the internet-facing service: it reads repositories only in development.
        if self.api_workspace_access == "local" and self.env not in {
            Environment.LOCAL,
            Environment.CI,
        }:
            msg = f"AIFP_API_WORKSPACE_ACCESS=local is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _sandbox_backend(self) -> Settings:
        # The local backend runs generated code as host processes: development and CI only.
        if self.sandbox_backend == "local" and self.env not in {Environment.LOCAL, Environment.CI}:
            msg = f"AIFP_SANDBOX_BACKEND=local is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        if self.document_parser == "sandbox" and self.sandbox_backend != "runner":
            msg = "AIFP_DOCUMENT_PARSER=sandbox needs AIFP_SANDBOX_BACKEND=runner"
            raise ValueError(msg)
        if self.sandbox_backend == "runner":
            key = self.sandbox_runner_key.get_secret_value() if self.sandbox_runner_key else ""
            key_id, _, secret = key.partition(":")
            if not self.sandbox_runner_url or not key_id or len(secret) < 32:
                msg = (
                    "AIFP_SANDBOX_BACKEND=runner needs AIFP_SANDBOX_RUNNER_URL and "
                    "AIFP_SANDBOX_RUNNER_KEY (<key id>:<secret of 32+ characters>)"
                )
                raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _production_safety(self) -> Settings:
        # 12 §2: refuse unsafe combinations outside local/ci.
        if self.env not in {Environment.LOCAL, Environment.CI} and not self.cookie_secure:
            msg = f"AIFP_COOKIE_SECURE=false is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        if self.heartbeat_s * 2 > self.job_lease_s:
            msg = "AIFP_HEARTBEAT_S must be at most half of AIFP_JOB_LEASE_S"
            raise ValueError(msg)
        if self.object_store is ObjectStoreKind.S3 and not self.s3_bucket:
            msg = "AIFP_S3_BUCKET is required when AIFP_OBJECT_STORE=s3"
            raise ValueError(msg)
        if not self.is_dev_like and self.mail_backend is MailBackend.CONSOLE:
            msg = f"AIFP_MAIL_BACKEND=console is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        if self.mail_backend is MailBackend.SMTP and not self.smtp_host:
            msg = "AIFP_SMTP_HOST is required when AIFP_MAIL_BACKEND=smtp"
            raise ValueError(msg)
        if not self.is_dev_like and self.smtp_security is SmtpSecurity.NONE:
            msg = f"AIFP_SMTP_SECURITY=none is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            FileVariantSettingsSource(settings_cls, os.environ),
        )

    @property
    def is_dev_like(self) -> bool:
        return self.env in {Environment.LOCAL, Environment.CI}

    @property
    def effective_mail_backend(self) -> MailBackend:
        if self.mail_backend is not None:
            return self.mail_backend
        return MailBackend.CONSOLE if self.is_dev_like else MailBackend.DISABLED


def known_env_keys() -> frozenset[str]:
    keys: set[str] = set()
    for name, field in Settings.model_fields.items():
        keys.add(env_key(name))
        if _is_secret(field):
            keys.add(env_key(name) + FILE_SUFFIX)
    return frozenset(keys)


def unknown_env_keys(environ: Mapping[str, str]) -> list[str]:
    """``AIFP_*`` keys this process does not read (logged as warnings; names only)."""
    known = known_env_keys()
    return sorted(k for k in environ if k.upper().startswith(ENV_PREFIX) and k.upper() not in known)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

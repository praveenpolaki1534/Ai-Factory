"""Platform settings (docs/AI_FACTORY/12 §8).

Configuration is env-only and prefixed ``AIFP_`` (03 §13). Every secret field also accepts a
``AIFP_<NAME>_FILE`` variant that points at a file (Docker secrets); setting both is an error.
Only keys that code actually reads are declared here; ``platform/deploy/.env.example`` must list
every one of them (checked in CI).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, model_validator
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

    @model_validator(mode="after")
    def _production_safety(self) -> Settings:
        # 12 §2: refuse unsafe combinations outside local/ci.
        if self.env not in {Environment.LOCAL, Environment.CI} and not self.cookie_secure:
            msg = f"AIFP_COOKIE_SECURE=false is not allowed when AIFP_ENV={self.env.value}"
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

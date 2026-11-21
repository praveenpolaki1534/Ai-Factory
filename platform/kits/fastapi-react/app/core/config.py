"""Settings from environment variables (and a local ``.env``); ``.env.example`` lists them all.

In production (``ENVIRONMENT=production``) the application refuses to start with the example
``SECRET_KEY`` or a short one: tokens signed with a known key can be forged by anyone.
"""

from __future__ import annotations

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET_KEY = "change-me-to-a-long-random-string-in-production"
MIN_SECRET_KEY_LENGTH = 32


class Settings(BaseSettings):
    # An empty value (DATABASE_URL= in a copied .env.example) keeps the default.
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    APP_NAME: str = "__APP_NAME__"
    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"
    # "json": one JSON object per line with the request id (for log collectors); "text" to read.
    LOG_FORMAT: str = "json"
    # SQLite needs no setup for local development; deployments set a PostgreSQL URL.
    DATABASE_URL: str = "sqlite:///./app.db"
    # Connections per process: workers x (pool + overflow) must stay below the server's limit.
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_RECYCLE_S: int = 1800
    SECRET_KEY: str = DEFAULT_SECRET_KEY
    # The access token (JWT) lives in the page's memory and expires quickly: a stolen one is of use
    # for minutes. The refresh token (an HttpOnly cookie) renews it, and lasts this many days from
    # its last use.
    ACCESS_TOKEN_MINUTES: int = 15
    REFRESH_TOKEN_DAYS: int = 14
    # The refresh cookie travels over HTTPS only. Unset: on in production, off otherwise (a local
    # http:// address). Never turn it off on a site served over HTTPS.
    COOKIE_SECURE: bool | None = None
    # Comma-separated origins allowed to call the API from a browser.
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Whether people can create their own account (with the default role).
    ALLOW_SIGNUP: bool = True
    # The first administrator, created at startup when both are set and the account is missing.
    ADMIN_EMAIL: str | None = None
    ADMIN_PASSWORD: str | None = None
    ADMIN_NAME: str = "Administrator"
    BCRYPT_ROUNDS: int = 12
    # Shared state between processes (rate limits); without it each process counts on its own.
    REDIS_URL: str | None = None
    # Attempts per client and window on sign-in, sign-up and password changes.
    AUTH_RATE_LIMIT: int = 10
    AUTH_RATE_WINDOW_S: int = 60
    # Multiplies every rate limit, the ones a feature sets with ``limit=`` included. The
    # platform's end-to-end tests raise it so a story's own requests never hit a limit.
    RATE_LIMIT_SCALE: float = 1.0
    # Uploaded and generated files: "local" (a directory) or "s3" (any S3-compatible service).
    STORAGE_BACKEND: str = "local"
    STORAGE_DIR: str = "./storage"
    S3_BUCKET: str | None = None
    S3_ENDPOINT_URL: str | None = None
    S3_REGION: str | None = None
    # The largest profile picture accepted (bytes); the web app shrinks photos before uploading.
    AVATAR_MAX_BYTES: int = 2 * 1024 * 1024
    # Background jobs (app/modules/jobs): how often an idle worker looks for work, and retries.
    JOBS_POLL_INTERVAL_S: float = 1.0
    JOBS_MAX_ATTEMPTS: int = 5
    # The built web app (frontend/dist), served by this process for end-to-end tests and demo
    # recordings: one origin for the screens and the API. Unset in production, where nginx
    # serves the web app (frontend/nginx.conf).
    FRONTEND_DIST: str | None = None

    @field_validator("DATABASE_URL")
    @classmethod
    def _psycopg(cls, value: str) -> str:
        """``postgres://`` and ``postgresql://`` use psycopg 3, the driver in requirements.txt."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @model_validator(mode="after")
    def _safe_in_production(self) -> Settings:
        if self.is_production and (
            self.SECRET_KEY == DEFAULT_SECRET_KEY
            or self.SECRET_KEY.startswith("change-me")
            or len(self.SECRET_KEY) < MIN_SECRET_KEY_LENGTH
        ):
            msg = (
                f"SECRET_KEY must be a random string of at least {MIN_SECRET_KEY_LENGTH} "
                "characters in production (python -c 'import secrets; print(secrets.token_urlsafe(48))')"
            )
            raise ValueError(msg)
        return self

    @property
    def is_production(self) -> bool:
        return self.ENVIRONMENT.lower() in {"production", "prod"}

    @property
    def cookie_secure(self) -> bool:
        return self.is_production if self.COOKIE_SECURE is None else self.COOKIE_SECURE

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]


settings = Settings()

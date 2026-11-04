"""sandbox-runner settings (docs/AI_FACTORY/12 §8). Env-only, prefixed ``AIFP_``."""

from __future__ import annotations

from enum import StrEnum

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    CI = "ci"
    STAGING = "staging"
    PRODUCTION = "production"


class SandboxRuntime(StrEnum):
    RUNC = "runc"  # reduced isolation: local/ci only
    RUNSC = "runsc"  # gVisor (ADR-005)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AIFP_", case_sensitive=False, extra="ignore", frozen=True
    )

    env: Environment = Environment.LOCAL
    sandbox_runtime: SandboxRuntime = SandboxRuntime.RUNSC

    @model_validator(mode="after")
    def _runc_only_in_dev(self) -> Settings:
        # 12 §2: `runc` is allowed only in local/ci; staging and production require gVisor.
        if self.sandbox_runtime is SandboxRuntime.RUNC and self.env not in {
            Environment.LOCAL,
            Environment.CI,
        }:
            msg = f"AIFP_SANDBOX_RUNTIME=runc is not allowed when AIFP_ENV={self.env.value}"
            raise ValueError(msg)
        return self

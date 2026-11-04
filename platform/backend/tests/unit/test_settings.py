from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_settings import SettingsError

from aifp.core.settings import Environment, LogFormat, Settings, known_env_keys, unknown_env_keys


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for key in list(os.environ):
        if key.upper().startswith("AIFP_"):
            monkeypatch.delenv(key)


def test_defaults() -> None:
    settings = Settings()
    assert settings.env is Environment.LOCAL
    assert settings.log_format is LogFormat.JSON
    assert settings.database_url is None
    assert settings.db_pool_size == 10
    assert settings.is_dev_like


def test_reads_prefixed_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIFP_ENV", "staging")
    monkeypatch.setenv("AIFP_DATABASE_URL", "postgresql+asyncpg://u:p@h/db")
    settings = Settings()
    assert settings.env is Environment.STAGING
    assert not settings.is_dev_like
    assert settings.database_url is not None
    assert settings.database_url.get_secret_value().endswith("@h/db")
    assert "p@h" not in repr(settings)


def test_secret_file_variant(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret = tmp_path / "db_url"
    secret.write_text("postgresql+asyncpg://u:from-file@h/db\n", encoding="utf-8")
    monkeypatch.setenv("AIFP_DATABASE_URL_FILE", str(secret))

    settings = Settings()

    assert settings.database_url is not None
    assert settings.database_url.get_secret_value() == "postgresql+asyncpg://u:from-file@h/db"


def test_secret_and_file_variant_together_is_an_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = tmp_path / "db_url"
    secret.write_text("x", encoding="utf-8")
    monkeypatch.setenv("AIFP_DATABASE_URL", "postgresql+asyncpg://u:p@h/db")
    monkeypatch.setenv("AIFP_DATABASE_URL_FILE", str(secret))

    with pytest.raises(SettingsError, match="Both AIFP_DATABASE_URL and AIFP_DATABASE_URL_FILE"):
        Settings()


def test_invalid_values_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AIFP_ENV", "prod")
    with pytest.raises(ValidationError):
        Settings()


def test_non_secret_fields_have_no_file_variant() -> None:
    keys = known_env_keys()
    assert "AIFP_DATABASE_URL_FILE" in keys
    assert "AIFP_DATABASE_MIGRATION_URL_FILE" in keys
    assert "AIFP_ENV_FILE" not in keys


def test_unknown_env_keys_are_reported_by_name() -> None:
    environ = {
        "AIFP_ENV": "local",
        "AIFP_DATABASE_URL_FILE": "/run/secrets/db",
        "AIFP_TYPO_KEY": "value",
        "PATH": "/usr/bin",
    }
    assert unknown_env_keys(environ) == ["AIFP_TYPO_KEY"]

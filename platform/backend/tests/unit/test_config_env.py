"""A generated app's example settings for the services the platform starts."""

from pathlib import Path

from aifp.adapters.config_env import example_env, parse


def test_example_values_are_read_with_quotes_comments_and_export() -> None:
    text = """
# the admin seeded on start-up
SUPERADMIN_EMAIL=admin@example.com
export SECRET_KEY="change me"
UPLOAD_DIR='/tmp/uploads'
MAX_UPLOAD_MB=25 # megabytes
lower_case=ignored
SUPERADMIN_EMAIL=second@example.com
not a line
"""
    assert parse(text) == {
        "SUPERADMIN_EMAIL": "admin@example.com",
        "SECRET_KEY": "change me",
        "UPLOAD_DIR": "/tmp/uploads",
        "MAX_UPLOAD_MB": "25",
    }


def test_a_repository_without_an_example_file_has_no_settings(tmp_path: Path) -> None:
    assert example_env(tmp_path) == {}
    (tmp_path / ".env.example").write_text("APP_NAME=LMS\n", encoding="utf-8")
    assert example_env(tmp_path) == {"APP_NAME": "LMS"}


def test_deployment_paths_urls_and_empty_values_are_left_to_the_app(tmp_path: Path) -> None:
    (tmp_path / ".env.example").write_text(
        "SUPERADMIN_EMAIL=admin@example.com\n"
        "UPLOAD_DIR=/app/uploads\n"
        "REDIS_URL=redis://redis:6379/0\n"
        "AI_API_KEY=\n"
        "AI_PROVIDER=fake\n",
        encoding="utf-8",
    )
    assert example_env(tmp_path) == {"SUPERADMIN_EMAIL": "admin@example.com", "AI_PROVIDER": "fake"}

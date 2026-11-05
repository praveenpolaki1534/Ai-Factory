from __future__ import annotations

import json
import logging

import pytest
import structlog

from aifp.core.logging import (
    REDACTED,
    configure_logging,
    get_logger,
    is_sensitive_key,
    redact_text,
    redaction_processor,
)
from aifp.core.settings import LogFormat


@pytest.mark.parametrize(
    ("raw", "leaked"),
    [
        ("postgresql+asyncpg://aifp_app:hunter2@db:5432/aifp", "hunter2"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi"),
        ("key=sk-ant-api03-abcdefghijklmnopqrstuvwxyz", "sk-ant-api03"),
        ("token aifp_pat_0123456789abcdefghij", "aifp_pat_0123456789"),
        # base64url: the part after a '-' or '_' is still the secret (built at runtime so secret
        # scanners do not flag the fixture)
        ("sent aifp_pat_" + "Ab3dEf-gH_iJkLmN0pQrStUvWx" + " to the CLI", "gH_iJkLmN0pQrStUvWx"),
        (
            "-----BEGIN PRIVATE KEY-----\nMIIEvQ\n-----END PRIVATE KEY-----",
            "MIIEvQ",
        ),
    ],
)
def test_redact_text_masks_secrets(raw: str, leaked: str) -> None:
    redacted = redact_text(raw)
    assert leaked not in redacted
    assert REDACTED in redacted


def test_redact_text_keeps_ordinary_text() -> None:
    text = "GET /api/v1/projects took 12 ms for user 0192f"
    assert redact_text(text) == text


@pytest.mark.parametrize(
    ("key", "sensitive"),
    [
        ("password", True),
        ("db_password", True),
        ("csrf_token", True),
        ("X-Api-Key", True),
        ("apikey", True),
        ("Authorization", True),
        ("set-cookie", True),
        ("client_secret", True),
        ("credentials", True),
        ("credential", True),
        ("credential_id", False),
        ("session_id", True),
        ("input_tokens", False),
        ("cache_read_input_tokens", False),
        ("max_tokens", False),
        ("tokenizer", False),
        ("passthrough", False),
        ("event", False),
    ],
)
def test_sensitive_key_detection(key: str, sensitive: bool) -> None:
    assert is_sensitive_key(key) is sensitive


def test_processor_masks_sensitive_keys_recursively() -> None:
    event = {
        "event": "provider.credential_saved",
        "api_key": "sk-live-whatever",
        "headers": {"Authorization": "Basic abc", "Accept": "json"},
        "items": [{"password": "x"}, "plain"],
        "count": 3,
    }
    result = redaction_processor(None, "info", event)

    assert result["event"] == "provider.credential_saved"
    assert result["api_key"] == REDACTED
    assert result["headers"] == {"Authorization": REDACTED, "Accept": "json"}
    assert result["items"] == [{"password": REDACTED}, "plain"]
    assert result["count"] == 3


def test_json_pipeline_redacts_stdlib_and_structlog_records(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", LogFormat.JSON)
    structlog.contextvars.bind_contextvars(request_id="req_test_1")
    try:
        get_logger("test").info("db.connect", url="postgresql://u:topsecret@h/db")
        logging.getLogger("uvicorn.error").info("dsn postgresql://u:topsecret2@h/db")
    finally:
        structlog.contextvars.clear_contextvars()

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == 2
    assert lines[0]["event"] == "db.connect"
    assert lines[0]["request_id"] == "req_test_1"
    assert lines[0]["level"] == "info"
    assert "topsecret" not in json.dumps(lines)

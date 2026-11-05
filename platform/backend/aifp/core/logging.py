"""Structured logging with correlation IDs and secret redaction (03 §13, 09).

All output is JSON (``AIFP_LOG_FORMAT=json``) or human-readable console lines in local dev.
Standard-library loggers (uvicorn, sqlalchemy, alembic) are routed through the same pipeline,
so the redaction processor sees every record.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

from aifp.core.settings import LogFormat, LogLevel

REDACTED = "[REDACTED]"

# Matched against whole ``_``-separated segments of the lower-cased key (``-`` folded to ``_``),
# so ``csrf_token`` and ``X-Api-Key`` are masked but usage counters like ``input_tokens`` are not.
_SENSITIVE_KEY_SEGMENTS = re.compile(
    r"(?:^|_)(?:password|passwd|pwd|secret|token|api_?key|authori[sz]ation|cookie|set_cookie|"
    r"private_key|credentials?|database_url|dsn|session)(?:_|$)"
)
_URL_CREDENTIALS = re.compile(r"(?P<prefix>[a-z][a-z0-9+.-]*://[^:/@\s]+:)[^@\s]+@", re.IGNORECASE)
_BEARER = re.compile(r"(?i)\b(bearer)\s+[a-z0-9._~+/=-]+")
_KNOWN_TOKENS = re.compile(
    # aifp_pat_ tokens are base64url, so `-` and `_` belong to the secret (09 SC-03).
    r"\b(aifp_pat_[A-Za-z0-9_-]{8,}|sk-ant-[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9]{20,})"
)
_PEM_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S
)

_MAX_DEPTH = 8


# Row identifiers whose names contain a sensitive segment but carry no secret material.
# (``session_id`` stays masked: it is half of the CSRF token's input.)
_IDENTIFIER_KEYS = frozenset({"credential_id", "credential_ids"})


def is_sensitive_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    normalised = key.lower().replace("-", "_")
    if normalised in _IDENTIFIER_KEYS:
        return False
    return _SENSITIVE_KEY_SEGMENTS.search(normalised) is not None


def redact_text(value: str) -> str:
    value = _PEM_BLOCK.sub(REDACTED, value)
    value = _URL_CREDENTIALS.sub(rf"\g<prefix>{REDACTED}@", value)
    value = _BEARER.sub(rf"\1 {REDACTED}", value)
    return _KNOWN_TOKENS.sub(REDACTED, value)


def _redact(value: Any, depth: int = 0) -> Any:
    if depth > _MAX_DEPTH:
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, Mapping):
        return {
            k: REDACTED if is_sensitive_key(k) else _redact(v, depth + 1) for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return type(value)(_redact(v, depth + 1) for v in value)
    return value


def redaction_processor(_logger: WrappedLogger, _method: str, event_dict: EventDict) -> EventDict:
    """Mask values under sensitive keys and secret-looking substrings in any string value."""
    redacted: MutableMapping[str, Any] = {}
    for key, value in event_dict.items():
        if key != "event" and is_sensitive_key(key):
            redacted[key] = REDACTED
        else:
            redacted[key] = _redact(value)
    return dict(redacted)


def _shared_processors() -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.stdlib.ExtraAdder(),
        redaction_processor,
    ]


def configure_logging(level: LogLevel = "INFO", fmt: LogFormat = LogFormat.JSON) -> None:
    shared = _shared_processors()
    renderer: Processor
    if fmt is LogFormat.CONSOLE:
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())
    else:
        renderer = structlog.processors.JSONRenderer()

    structlog.configure(
        processors=[
            *shared,
            structlog.processors.format_exc_info,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lib_logger = logging.getLogger(name)
        lib_logger.handlers.clear()
        lib_logger.propagate = True
        # uvicorn sets its own levels (e.g. --log-level warning); AIFP_LOG_LEVEL decides here.
        lib_logger.setLevel(logging.NOTSET)


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.stdlib.get_logger(name)
    return logger

"""Mail backends (FR-IAM-05: console mailer in dev; SMTP elsewhere)."""

from __future__ import annotations

import email
import smtplib
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import SecretStr

from aifp.core.mailer import Email, OutboxMailer, SmtpMailer, create_mailer, send_quietly
from aifp.core.settings import Environment, MailBackend, Settings, SmtpSecurity

MESSAGE = Email(to="ada@example.test", subject="Reset", text="Link: https://app/#token=abc")


def _only_eml(directory: Path) -> bytes:
    [path] = list(directory.glob("*.eml"))
    return path.read_bytes()


async def test_outbox_writes_an_eml_file(tmp_path: Path) -> None:
    await OutboxMailer(tmp_path, "AI Factory <no-reply@localhost>").send(MESSAGE)
    parsed = email.message_from_bytes(_only_eml(tmp_path))
    assert parsed["To"] == "ada@example.test"
    assert parsed["Subject"] == "Reset"
    assert "#token=abc" in parsed.get_payload()


class FakeSmtp:
    calls: ClassVar[list[tuple[str, Any]]] = []

    def __init__(self, host: str, port: int, timeout: float, **_kw: Any) -> None:
        FakeSmtp.calls.append(("connect", (host, port)))

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *_exc: object) -> None:
        FakeSmtp.calls.append(("quit", None))

    def starttls(self, context: Any) -> None:
        FakeSmtp.calls.append(("starttls", None))

    def login(self, username: str, password: str) -> None:
        FakeSmtp.calls.append(("login", username))

    def send_message(self, message: Any) -> None:
        FakeSmtp.calls.append(("send", message["To"]))


async def test_smtp_uses_starttls_and_login(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSmtp.calls = []
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    smtp = SmtpMailer(
        host="smtp.example.test",
        port=587,
        security=SmtpSecurity.STARTTLS,
        sender="AI Factory <no-reply@example.test>",
        username="mailer",
        password="secret",
    )
    await smtp.send(MESSAGE)
    assert [c[0] for c in FakeSmtp.calls] == ["connect", "starttls", "login", "send", "quit"]


async def test_send_quietly_swallows_and_logs_failures() -> None:
    class Broken:
        async def send(self, email: Email) -> None:
            raise ConnectionRefusedError("smtp down")

    await send_quietly(Broken(), MESSAGE)  # must not raise


def test_backend_selection_and_safety(tmp_path: Path) -> None:
    assert isinstance(create_mailer(Settings(mail_outbox_dir=str(tmp_path))), OutboxMailer)
    production = Settings(env=Environment.PRODUCTION)
    assert production.effective_mail_backend is MailBackend.DISABLED
    assert create_mailer(production) is None
    smtp = Settings(
        env=Environment.PRODUCTION,
        mail_backend=MailBackend.SMTP,
        smtp_host="smtp.example.test",
        smtp_password=SecretStr("pw"),
    )
    assert isinstance(create_mailer(smtp), SmtpMailer)
    with pytest.raises(ValueError, match="console is not allowed"):
        Settings(env=Environment.PRODUCTION, mail_backend=MailBackend.CONSOLE)
    with pytest.raises(ValueError, match="AIFP_SMTP_HOST is required"):
        Settings(mail_backend=MailBackend.SMTP)
    with pytest.raises(ValueError, match="SMTP_SECURITY=none"):
        Settings(
            env=Environment.STAGING,
            mail_backend=MailBackend.SMTP,
            smtp_host="smtp.example.test",
            smtp_security=SmtpSecurity.NONE,
        )

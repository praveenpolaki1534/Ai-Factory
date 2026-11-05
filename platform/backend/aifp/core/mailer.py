"""Outgoing email (FR-IAM-02/05; 02 §11: "console mailer in dev").

- ``console`` (local/ci only): each message is written as an ``.eml`` file to
  ``AIFP_MAIL_OUTBOX_DIR`` and only its path and subject are logged. Links in these messages
  carry one-time tokens, so message bodies never go to the log stream.
- ``smtp``: stdlib ``smtplib`` in a worker thread, STARTTLS or implicit TLS.
- ``disabled``: no mailer; features that need email say so (503) instead of pretending to send.

Callers send after the HTTP response (background task): delivery time and failures never change
what the client sees, which keeps password-reset requests free of account-enumeration signals.
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from typing import Protocol

from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.settings import MailBackend, Settings, SmtpSecurity

log = get_logger(__name__)

SMTP_TIMEOUT_S = 20.0


@dataclass(frozen=True, slots=True)
class Email:
    to: str
    subject: str
    text: str


class Mailer(Protocol):
    async def send(self, email: Email) -> None: ...


def build_message(email: Email, sender: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = email.to
    message["Subject"] = email.subject
    message["Date"] = formatdate(localtime=False, usegmt=True)
    message["Message-ID"] = make_msgid(domain="aifp.local")
    message.set_content(email.text)
    return message


class OutboxMailer:
    """Development mailer: one ``.eml`` file per message in an outbox directory."""

    def __init__(self, outbox: Path, sender: str) -> None:
        self.outbox = outbox
        self.sender = sender

    async def send(self, email: Email) -> None:
        message = build_message(email, self.sender)
        self.outbox.mkdir(parents=True, exist_ok=True)
        path = self.outbox / f"{uuid7()}.eml"
        await asyncio.to_thread(path.write_bytes, message.as_bytes())
        log.info("mail.outbox", subject=email.subject, path=str(path))


class SmtpMailer:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        security: SmtpSecurity,
        sender: str,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.security = security
        self.sender = sender
        self.username = username
        self.password = password

    def _deliver(self, message: EmailMessage) -> None:
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if self.security is SmtpSecurity.TLS:
            smtp = smtplib.SMTP_SSL(self.host, self.port, timeout=SMTP_TIMEOUT_S, context=context)
        else:
            smtp = smtplib.SMTP(self.host, self.port, timeout=SMTP_TIMEOUT_S)
        with smtp:
            if self.security is SmtpSecurity.STARTTLS:
                smtp.starttls(context=context)
            if self.username and self.password:
                smtp.login(self.username, self.password)
            smtp.send_message(message)

    async def send(self, email: Email) -> None:
        await asyncio.to_thread(self._deliver, build_message(email, self.sender))
        log.info("mail.sent", subject=email.subject)


def create_mailer(settings: Settings) -> Mailer | None:
    backend = settings.effective_mail_backend
    if backend is MailBackend.CONSOLE:
        return OutboxMailer(Path(settings.mail_outbox_dir), settings.mail_from)
    if backend is MailBackend.SMTP:
        assert settings.smtp_host is not None  # enforced by Settings
        password = settings.smtp_password
        return SmtpMailer(
            host=settings.smtp_host,
            port=settings.smtp_port,
            security=settings.smtp_security,
            sender=settings.mail_from,
            username=settings.smtp_username,
            password=password.get_secret_value() if password is not None else None,
        )
    return None


async def send_quietly(mailer: Mailer, email: Email) -> None:
    """Background delivery: failures are logged (type and subject only), never raised."""
    try:
        await mailer.send(email)
    except Exception as exc:
        log.error("mail.failed", subject=email.subject, error_type=type(exc).__name__)

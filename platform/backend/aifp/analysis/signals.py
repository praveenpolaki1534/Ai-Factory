"""The AppModel's ``integrations`` and ``events`` read from the source, with no model (18 T0).

Until AppModel 1.5.0 both lists were always empty (15 §6.1 names them, nothing filled them).
They are what a reverse-engineering report and a migration plan need to say which outside
services an application talks to and which domain events it raises.

- **Integrations** come from two kinds of evidence: configuration keys with a known prefix
  (``MAIL_HOST`` is mail, ``STRIPE_SECRET`` is payments) and SDK packages in the manifests
  (``stripe/stripe-php``, ``@aws-sdk/client-s3``, ``twilio``). One integration per service,
  with every key and package that named it. The database the application runs on is not an
  integration: it is the AppModel's entities.
- **Events** come from each framework's own conventions: Laravel event classes, listeners and
  ``event(new X)`` dispatches; Spring ``@EventListener`` methods and ``publishEvent(new X(...))``;
  MediatR ``INotificationHandler<X>`` and ``Publish(new X(...))``; Node ``emitter.on('x')`` and
  ``.emit('x')``; Flask/blinker ``signal('x')``. An event with a listener but no dispatch found,
  or the reverse, is still listed; its confidence is lower.

Everything is evidence-backed (``provenance.source_refs``). Nothing is guessed from names alone.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from aifp.analysis import source
from aifp.analysis.appmodel import provenance
from aifp.analysis.source import slug

# (id, kind, label, config key prefixes, package name fragments)
SERVICES: tuple[tuple[str, str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "mail",
        "smtp",
        "E-mail (SMTP)",
        ("MAIL_", "SMTP_", "EMAIL_HOST", "spring.mail."),
        (
            "nodemailer",
            "symfony/mailer",
            "flask-mail",
            "fastapi-mail",
            "spring-boot-starter-mail",
            "mailkit",
        ),
    ),
    ("sendgrid", "email_api", "SendGrid", ("SENDGRID_",), ("sendgrid",)),
    ("mailgun", "email_api", "Mailgun", ("MAILGUN_",), ("mailgun",)),
    ("postmark", "email_api", "Postmark", ("POSTMARK_",), ("postmark",)),
    ("stripe", "payments", "Stripe", ("STRIPE_",), ("stripe",)),
    ("paypal", "payments", "PayPal", ("PAYPAL_",), ("paypal",)),
    ("razorpay", "payments", "Razorpay", ("RAZORPAY_",), ("razorpay",)),
    ("braintree", "payments", "Braintree", ("BRAINTREE_",), ("braintree",)),
    ("twilio", "sms", "Twilio", ("TWILIO_",), ("twilio",)),
    ("vonage", "sms", "Vonage", ("VONAGE_", "NEXMO_"), ("vonage", "nexmo")),
    (
        "s3",
        "storage",
        "Amazon S3 / AWS",
        ("AWS_", "S3_"),
        ("aws-sdk", "@aws-sdk", "boto3", "league/flysystem-aws-s3", "awssdk"),
    ),
    (
        "azure_blob",
        "storage",
        "Azure Storage",
        ("AZURE_STORAGE",),
        ("azure-storage", "azure.storage"),
    ),
    (
        "gcs",
        "storage",
        "Google Cloud Storage",
        ("GCS_", "GOOGLE_CLOUD_STORAGE"),
        ("google-cloud-storage", "@google-cloud/storage"),
    ),
    (
        "redis",
        "cache_queue",
        "Redis",
        ("REDIS_", "spring.redis.", "spring.data.redis."),
        ("redis", "ioredis", "predis", "stackexchange.redis"),
    ),
    (
        "rabbitmq",
        "queue",
        "RabbitMQ",
        ("RABBITMQ_", "AMQP_", "spring.rabbitmq."),
        ("amqplib", "pika", "php-amqplib", "spring-boot-starter-amqp", "rabbitmq.client"),
    ),
    (
        "kafka",
        "queue",
        "Kafka",
        ("KAFKA_", "spring.kafka."),
        ("kafkajs", "confluent-kafka", "spring-kafka"),
    ),
    ("pusher", "realtime", "Pusher", ("PUSHER_",), ("pusher",)),
    ("firebase", "push", "Firebase", ("FIREBASE_", "FCM_"), ("firebase",)),
    ("sentry", "monitoring", "Sentry", ("SENTRY_",), ("sentry",)),
    ("algolia", "search", "Algolia", ("ALGOLIA_",), ("algolia",)),
    (
        "elasticsearch",
        "search",
        "Elasticsearch",
        ("ELASTICSEARCH_", "ELASTIC_"),
        ("elasticsearch", "@elastic/elasticsearch"),
    ),
    ("openai", "ai", "OpenAI", ("OPENAI_",), ("openai",)),
    ("anthropic", "ai", "Anthropic", ("ANTHROPIC_",), ("anthropic",)),
    (
        "google_oauth",
        "identity",
        "Google sign-in",
        ("GOOGLE_CLIENT_", "GOOGLE_OAUTH"),
        ("google-auth", "passport-google"),
    ),
    ("auth0", "identity", "Auth0", ("AUTH0_",), ("auth0",)),
    ("okta", "identity", "Okta", ("OKTA_",), ("okta",)),
    ("slack", "chat", "Slack", ("SLACK_",), ("@slack/", "slack_sdk", "slack-notifier")),
)
MAX_PER_KIND = 60

# Manifest readers: (file name, how dependency names are read).
_PACKAGE_JSON = "package.json"
_COMPOSER = "composer.json"
_REQUIREMENTS = re.compile(r"^\s*([A-Za-z0-9_.\-\[\]]+)", re.MULTILINE)
_MAVEN = re.compile(r"<artifactId>\s*([^<\s]+)\s*</artifactId>")
_GRADLE = re.compile(r"""['"]([\w.\-]+):([\w.\-]+)(?::[^'"]*)?['"]""")
_NUGET = re.compile(r'<PackageReference\s+Include="([^"]+)"', re.IGNORECASE)


def _manifest_packages(root: Path) -> list[tuple[str, str]]:
    """``(package name, manifest path)`` for every dependency the manifests declare."""
    found: list[tuple[str, str]] = []
    for path in source.files(root, (_PACKAGE_JSON, _COMPOSER)):
        rel = path.relative_to(root).as_posix()
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        keys = (
            ("dependencies", "devDependencies")
            if path.name == _PACKAGE_JSON
            else ("require", "require-dev")
        )
        for key in keys:
            section = data.get(key)
            if isinstance(section, dict):
                found += [(str(name), rel) for name in section]
    for path in source.files(root, ("requirements.txt", "requirements.in")):
        rel = path.relative_to(root).as_posix()
        text = _read(path)
        found += [(m.group(1).split("[")[0], rel) for m in _REQUIREMENTS.finditer(text)
                  if not m.group(1).startswith(("-", "#"))]  # fmt: skip
    for path in source.files(root, ("pyproject.toml",)):
        rel = path.relative_to(root).as_posix()
        try:
            data = tomllib.loads(_read(path))
        except tomllib.TOMLDecodeError:
            continue
        deps = (data.get("project") or {}).get("dependencies") or []
        found += [(re.split(r"[<>=!~;\[ ]", str(d), maxsplit=1)[0], rel) for d in deps]
    for path in source.files(root, ("pom.xml",)):
        found += [(m.group(1), path.relative_to(root).as_posix())
                  for m in _MAVEN.finditer(_read(path))]  # fmt: skip
    for path in source.files(root, ("build.gradle", "build.gradle.kts")):
        found += [(m.group(2), path.relative_to(root).as_posix())
                  for m in _GRADLE.finditer(_read(path))]  # fmt: skip
    for path in source.files(root, (".csproj",)):
        found += [(m.group(1), path.relative_to(root).as_posix())
                  for m in _NUGET.finditer(_read(path))]  # fmt: skip
    return found


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > source.MAX_FILE_BYTES:
            return ""
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return ""


def integrations(root: Path, config: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The outside services the application uses, one per service, with their evidence."""
    packages = _manifest_packages(root)
    found: list[dict[str, Any]] = []
    for service_id, kind, label, prefixes, fragments in SERVICES:
        keys = [
            c for c in config
            if isinstance(c.get("key"), str)
            and any(str(c["key"]).upper().startswith(p.upper()) for p in prefixes)
        ]  # fmt: skip
        used = [(name, ref) for name, ref in packages
                if any(f.lower() in name.lower() for f in fragments)]  # fmt: skip
        if not keys and not used:
            continue
        refs = [str(c.get("source_ref") or "") for c in keys] + [ref for _, ref in used]
        found.append(
            {
                "id": f"INT-{slug(service_id)}",
                "name": label,
                "kind": kind,
                "config_keys": [str(c["key"]) for c in keys],
                "packages": sorted({name for name, _ in used}),
                "test_strategy": "stub",
                "provenance": provenance(
                    [r for r in refs if r], "config_and_manifests", 0.9 if used else 0.75
                ),
            }
        )
    return found


# --- events ------------------------------------------------------------------------------------

_LARAVEL_DISPATCH = re.compile(r"\b(?:event|broadcast|Event::dispatch)\s*\(\s*new\s+\\?([\w\\]+)")
_LARAVEL_DISPATCHABLE = re.compile(r"\b([A-Z]\w+)::dispatch\s*\(")
_LARAVEL_HANDLE = re.compile(r"function\s+handle\s*\(\s*\\?([\w\\]+)\s+\$\w+")
_LARAVEL_LISTEN = re.compile(r"Event::listen\s*\(\s*\\?([\w\\]+)::class")
_SPRING_LISTENER = re.compile(
    r"@(?:EventListener|TransactionalEventListener)[\s\S]{0,200}?"
    r"\w+\s*\(\s*(?:final\s+)?([A-Z]\w+)\s+\w+\s*\)"
)
_SPRING_PUBLISH = re.compile(r"publishEvent\s*\(\s*new\s+([A-Z]\w+)\s*\(")
_MEDIATR_HANDLER = re.compile(r"INotificationHandler\s*<\s*([A-Z]\w+)\s*>")
_MEDIATR_PUBLISH = re.compile(r"\.Publish\s*\(\s*new\s+([A-Z]\w+)\s*[({]")
_NODE_ON = re.compile(r"""\.(?:on|once|addListener)\(\s*(['"])([\w:.\-]+)\1""")
_NODE_EMIT = re.compile(r"""\.emit\(\s*(['"])([\w:.\-]+)\1""")
_BLINKER = re.compile(r"""\bsignal\(\s*(['"])([\w:.\-]+)\1""")
# Node's own stream and server events are not domain events.
_NODE_BUILTIN = frozenset({"error", "close", "data", "end", "finish", "listening", "connection",
                           "request", "exit", "message", "open", "ready", "SIGINT", "SIGTERM",
                           "uncaughtException", "unhandledRejection", "drain", "line"})  # fmt: skip


class _Events:
    def __init__(self) -> None:
        self.by_name: dict[str, dict[str, Any]] = {}

    def add(self, name: str, ref: str, *, listener: str | None = None, dispatch: bool = False,
            extractor: str) -> None:  # fmt: skip
        short = name.rsplit("\\", 1)[-1]
        event = self.by_name.setdefault(
            short, {"name": short, "listeners": [], "dispatched_by": [], "refs": [],
                    "extractor": extractor},
        )  # fmt: skip
        if listener and listener not in event["listeners"]:
            event["listeners"].append(listener)
        if dispatch and ref not in event["dispatched_by"]:
            event["dispatched_by"].append(ref)
        event["refs"].append(ref)

    def as_list(self) -> list[dict[str, Any]]:
        out = []
        for name in sorted(self.by_name)[:MAX_PER_KIND]:
            e = self.by_name[name]
            both = bool(e["listeners"]) and bool(e["dispatched_by"])
            out.append(
                {
                    "id": f"EVT-{slug(name)}",
                    "name": name,
                    "listeners": e["listeners"],
                    "dispatched_by": e["dispatched_by"][:10],
                    "provenance": provenance(e["refs"][:12], e["extractor"], 0.9 if both else 0.7),
                }
            )
        return out


def events(root: Path, stack: str) -> list[dict[str, Any]]:
    """The domain events the application raises and listens to, by its framework's conventions."""
    found = _Events()
    family = stack.split("@", 1)[0]
    if family == "laravel":
        _laravel(root, found)
    elif family == "spring":
        _java(root, found)
    elif family == "aspnetcore":
        _dotnet(root, found)
    elif family in {"express"}:
        _node(root, found)
    elif family == "flask":
        _python(root, found)
    return found.as_list()


def _each(root: Path, suffixes: tuple[str, ...], *, hash_comments: bool = False) -> Any:
    for path in source.files(root, suffixes):
        loaded = source.load(root, path, hash_comments=hash_comments)
        if loaded is not None:
            yield loaded


def _laravel(root: Path, found: _Events) -> None:
    for src in _each(root, (".php",)):
        in_events = src.path.startswith("app/Events/")
        if in_events:
            cls = re.search(r"\bclass\s+([A-Z]\w+)", src.text)
            if cls:
                found.add(cls.group(1), src.ref(cls.start()), extractor="laravel_events")
        if src.path.startswith("app/Listeners/"):
            cls = re.search(r"\bclass\s+([A-Z]\w+)", src.text)
            for m in _LARAVEL_HANDLE.finditer(src.text):
                found.add(
                    m.group(1),
                    src.ref(m.start()),
                    listener=cls.group(1) if cls else src.path,
                    extractor="laravel_events",
                )
        for m in _LARAVEL_LISTEN.finditer(src.text):
            found.add(m.group(1), src.ref(m.start()), listener=src.path, extractor="laravel_events")
        for m in _LARAVEL_DISPATCH.finditer(src.text):
            found.add(m.group(1), src.ref(m.start()), dispatch=True, extractor="laravel_events")
        for m in _LARAVEL_DISPATCHABLE.finditer(src.text):
            if m.group(1).rsplit("\\", 1)[-1] in found.by_name:  # a known event class only
                found.add(m.group(1), src.ref(m.start()), dispatch=True, extractor="laravel_events")


def _java(root: Path, found: _Events) -> None:
    for src in _each(root, (".java", ".kt")):
        cls = re.search(r"\bclass\s+([A-Z]\w+)", src.text)
        owner = cls.group(1) if cls else src.path
        for m in _SPRING_LISTENER.finditer(src.text):
            found.add(m.group(1), src.ref(m.start()), listener=owner, extractor="spring_events")
        for m in _SPRING_PUBLISH.finditer(src.text):
            found.add(m.group(1), src.ref(m.start()), dispatch=True, extractor="spring_events")


def _dotnet(root: Path, found: _Events) -> None:
    for src in _each(root, (".cs",)):
        cls = re.search(r"\bclass\s+([A-Z]\w+)", src.text)
        owner = cls.group(1) if cls else src.path
        for m in _MEDIATR_HANDLER.finditer(src.text):
            found.add(m.group(1), src.ref(m.start()), listener=owner, extractor="mediatr_events")
        for m in _MEDIATR_PUBLISH.finditer(src.text):
            found.add(m.group(1), src.ref(m.start()), dispatch=True, extractor="mediatr_events")


def _node(root: Path, found: _Events) -> None:
    for src in _each(root, (".js", ".ts", ".mjs", ".cjs")):
        for m in _NODE_ON.finditer(src.text):
            if m.group(2) not in _NODE_BUILTIN:
                found.add(
                    m.group(2), src.ref(m.start()), listener=src.path, extractor="node_events"
                )
        for m in _NODE_EMIT.finditer(src.text):
            if m.group(2) not in _NODE_BUILTIN:
                found.add(m.group(2), src.ref(m.start()), dispatch=True, extractor="node_events")


def _python(root: Path, found: _Events) -> None:
    for src in _each(root, (".py",), hash_comments=True):
        for m in _BLINKER.finditer(src.text):
            found.add(m.group(2), src.ref(m.start()), dispatch=True, extractor="blinker_signals")


def fill(root: Path, model: dict[str, Any]) -> dict[str, Any]:
    """``model`` with its ``integrations`` and ``events`` read from ``root`` (AppModel 1.5.0)."""
    model["integrations"] = integrations(root, list(model.get("config") or []))
    model["events"] = events(root, str((model.get("source") or {}).get("stack") or ""))
    return model

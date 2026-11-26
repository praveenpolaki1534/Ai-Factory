"""AppModel 1.5.0: integrations and events read from the source (18 T0)."""

from __future__ import annotations

import json
from pathlib import Path

from aifp.analysis import signals
from aifp.analysis.extract import analyse

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return root


def test_integrations_from_config_keys_and_manifest_packages(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "package.json": json.dumps(
                {"dependencies": {"stripe": "^14", "@aws-sdk/client-s3": "^3", "express": "^4"}}
            ),
            "requirements.txt": "twilio==9.0\n# a comment\n-r base.txt\n",
        },
    )
    config = [
        {"key": "STRIPE_SECRET", "secret": True, "source_ref": ".env.example:3"},
        {"key": "MAIL_HOST", "source_ref": ".env.example:4"},
        {"key": "DB_HOST", "source_ref": ".env.example:5"},
    ]
    found = {i["id"]: i for i in signals.integrations(root, config)}
    assert set(found) == {"INT-stripe", "INT-s3", "INT-twilio", "INT-mail"}
    assert found["INT-stripe"]["config_keys"] == ["STRIPE_SECRET"]
    assert found["INT-stripe"]["packages"] == ["stripe"]
    assert found["INT-stripe"]["provenance"]["source_refs"] == [".env.example:3", "package.json"]
    assert found["INT-mail"]["provenance"]["confidence"] == 0.75  # keys only, no SDK
    assert found["INT-twilio"]["kind"] == "sms"
    # The database is the entities, never an integration.
    assert not any("DB_HOST" in i["config_keys"] for i in found.values())


def test_laravel_events_with_listeners_and_dispatches(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "app/Events/OrderPlaced.php": "<?php\nnamespace App\\Events;\nclass OrderPlaced {}\n",
            "app/Listeners/SendReceipt.php": (
                "<?php\nclass SendReceipt {\n"
                "  public function handle(OrderPlaced $event): void {}\n}\n"
            ),
            "app/Services/Checkout.php": (
                "<?php\nclass Checkout {\n  function place() {\n"
                "    // event(new Ignored());\n    event(new OrderPlaced($order));\n  }\n}\n"
            ),
        },
    )
    found = signals.events(root, "laravel@11")
    assert [e["name"] for e in found] == ["OrderPlaced"]
    event = found[0]
    assert event["id"] == "EVT-order-placed"
    assert event["listeners"] == ["SendReceipt"]
    assert event["dispatched_by"] == ["app/Services/Checkout.php:5"]
    assert event["provenance"]["confidence"] == 0.9


def test_spring_mediatr_node_and_blinker_events(tmp_path: Path) -> None:
    write(
        tmp_path / "java",
        {
            "src/Notify.java": (
                "class Notify {\n  @EventListener\n  public void on(BookingMade event) {}\n}\n"
            ),
            "src/Book.java": (
                "class Book { void x() { publisher.publishEvent(new BookingMade(1)); } }"
            ),
        },
    )
    assert [(e["name"], e["listeners"]) for e in signals.events(tmp_path / "java", "spring@3")] == [
        ("BookingMade", ["Notify"])
    ]
    write(
        tmp_path / "cs",
        {"H.cs": "public class Mailer : INotificationHandler<UserJoined> {}\n"
                 "class S { void x() { _m.Publish(new UserJoined { Id = 1 }); } }\n"},
    )  # fmt: skip
    dotnet = signals.events(tmp_path / "cs", "aspnetcore@8")
    assert (dotnet[0]["name"], dotnet[0]["listeners"]) == ("UserJoined", ["Mailer"])
    write(
        tmp_path / "js",
        {"bus.js": "bus.on('task:done', h);\nbus.emit('task:done', t);\nserver.on('error', e);\n"},
    )
    assert [e["name"] for e in signals.events(tmp_path / "js", "express")] == ["task:done"]
    write(tmp_path / "py", {"s.py": "from blinker import signal\nloan_due = signal('loan-due')\n"})
    assert [e["name"] for e in signals.events(tmp_path / "py", "flask")] == ["loan-due"]


def test_the_laravel_fixture_gets_its_mail_integration() -> None:
    model = analyse(FIXTURES / "laravel-mini")["app_model"]
    assert model["schema_version"] == "1.5.0"
    assert [i["id"] for i in model["integrations"]] == ["INT-mail"]
    assert model["integrations"][0]["config_keys"] == ["MAIL_MAILER", "MAIL_HOST", "MAIL_PORT"]
    assert model["events"] == []

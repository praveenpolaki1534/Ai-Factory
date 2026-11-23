"""The pinned scanners of the ``security`` gate (G-21): the Semgrep and gitleaks report parsers,
the bundled rules' shape, and how the gate runs them or records them as not run.

The scanner image itself is not built or run here (no Docker): the reports below are written in
the tools' documented JSON shapes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml

from aifp.core.settings import Settings
from aifp.gates import runner as gate_runner
from aifp.gates import scanners
from aifp.gates.runner import GateRunner
from aifp.orchestrator.checkpoints import soften_audit
from aifp.sandbox.client import ExecResult, SandboxUnavailableError
from aifp.sandbox.service import SandboxRef

RULES_DIR = Path(__file__).parents[3] / "sandbox-images" / "scanners" / "semgrep-rules"


def semgrep_result(
    rule: str, path: str, line: int, severity: str, confidence: str | None, message: str = "m"
) -> dict[str, Any]:
    metadata: dict[str, Any] = {"category": "security", "cwe": "CWE-89"}
    if confidence:
        metadata["confidence"] = confidence
    return {
        "check_id": f"opt.aifp.semgrep-rules.{rule}",
        "path": path,
        "start": {"line": line, "col": 5, "offset": 120},
        "end": {"line": line, "col": 60, "offset": 175},
        "extra": {
            "message": message,
            "severity": severity,
            "metadata": metadata,
            "lines": "requires login",
            "fingerprint": "requires login",
            "is_ignored": False,
            "engine_kind": "OSS",
        },
    }


SEMGREP_REPORT = json.dumps(
    {
        "version": "1.97.0",
        "results": [
            semgrep_result(
                "aifp-python-sql-string-format",
                "backend/app/modules/orders/service.py",
                42,
                "ERROR",
                "HIGH",
                "SQL built by string formatting:   a value in the text\nbecomes part of it.",
            ),
            semgrep_result(
                "aifp-python-subprocess-shell-literal",
                "backend/app/jobs.py",
                7,
                "WARNING",
                "MEDIUM",
            ),
            semgrep_result(
                "aifp-python-tls-verification-disabled",
                "backend/tests/test_client.py",
                12,
                "ERROR",
                "HIGH",
            ),
            semgrep_result(
                "aifp-js-eval-dynamic", "/workspace/frontend/src/x.ts", 3, "ERROR", None
            ),
        ],
        "errors": [],
        "paths": {"scanned": ["backend/app/modules/orders/service.py", "backend/app/jobs.py"]},
        "skipped_rules": [],
    }
)

GITLEAKS_REPORT = json.dumps(
    [
        {
            "Description": "Identified a pattern that may indicate AWS credentials.",
            "StartLine": 14,
            "EndLine": 14,
            "StartColumn": 18,
            "EndColumn": 37,
            "Match": "AKIAIOSFODNN7EXAMPLE",
            "Secret": "AKIAIOSFODNN7EXAMPLE",
            "File": "backend/app/storage.py",
            "SymlinkFile": "",
            "Commit": "",
            "Entropy": 3.68,
            "Author": "",
            "Email": "",
            "Date": "",
            "Message": "",
            "Tags": [],
            "RuleID": "aws-access-token",
            "Fingerprint": "backend/app/storage.py:aws-access-token:14",
        },
        {
            "Description": "Detected a Generic API Key.",
            "StartLine": 3,
            "Match": "REDACTED",
            "Secret": "REDACTED",
            "File": "frontend/src/config.ts",
            "RuleID": "generic-api-key",
            "Fingerprint": "frontend/src/config.ts:generic-api-key:3",
        },
        {
            "Description": "Identified a Private Key.",
            "StartLine": 1,
            "Match": "REDACTED",
            "Secret": "REDACTED",
            "File": "backend/tests/fixtures/key.pem",
            "RuleID": "private-key",
            "Fingerprint": "backend/tests/fixtures/key.pem:private-key:1",
        },
        {
            "Description": "Identified a pattern that may indicate AWS credentials.",
            "StartLine": 14,
            "Match": "REDACTED",
            "Secret": "REDACTED",
            "File": "backend/app/storage.py",
            "RuleID": "aws-access-token",
            "Fingerprint": "backend/app/storage.py:aws-access-token:14",
        },
    ]
)


# --- Semgrep ------------------------------------------------------------------------------------


def test_semgrep_blocks_on_high_confidence_errors_and_warns_on_the_rest() -> None:
    audit = scanners.parse_semgrep(SEMGREP_REPORT)
    assert audit.ran
    (blocker,) = audit.blockers
    assert blocker == {
        "severity": "error",
        "source": "scanner",
        "tool": "semgrep",
        "file": "backend/app/modules/orders/service.py",
        "line": 42,
        "summary": "backend/app/modules/orders/service.py:42: SQL built by string formatting: "
        "a value in the text becomes part of it.",
        "rules": ["aifp-python-sql-string-format"],
        "confidence": "high",
    }
    assert [(w["file"], w["rules"][0]) for w in audit.warnings] == [
        ("backend/app/jobs.py", "aifp-python-subprocess-shell-literal"),  # medium confidence
        ("backend/tests/test_client.py", "aifp-python-tls-verification-disabled"),  # a test
        ("frontend/src/x.ts", "aifp-js-eval-dynamic"),  # no confidence stated
    ]
    assert all(w["severity"] == "warning" for w in audit.warnings)


def test_semgrep_with_no_findings_ran_and_found_nothing() -> None:
    audit = scanners.parse_semgrep('{"version": "1.97.0", "results": [], "errors": []}')
    assert (audit.ran, audit.blockers, audit.warnings) == (True, [], [])


@pytest.mark.parametrize(
    "output", ["", "semgrep: command not found", '{"errors": [{"message": "x"}]}', "{not json"]
)
def test_semgrep_output_without_a_report_is_not_run(output: str) -> None:
    audit = scanners.parse_semgrep(output)
    assert (audit.ran, audit.reason) == (False, "semgrep produced no report")
    assert audit.blockers == []


# --- gitleaks -----------------------------------------------------------------------------------


def test_gitleaks_blocks_on_an_issuers_key_shape_and_warns_on_generic_and_test_hits() -> None:
    audit = scanners.parse_gitleaks(GITLEAKS_REPORT)
    assert audit.ran
    (blocker,) = audit.blockers  # the same place reported twice is one finding
    assert (blocker["file"], blocker["line"], blocker["rules"]) == (
        "backend/app/storage.py",
        14,
        ["aws-access-token"],
    )
    assert (blocker["severity"], blocker["source"], blocker["tool"]) == (
        "error",
        "scanner",
        "gitleaks",
    )
    assert [(w["file"], w["rules"][0]) for w in audit.warnings] == [
        ("backend/tests/fixtures/key.pem", "private-key"),  # a fixture
        ("frontend/src/config.ts", "generic-api-key"),  # an entropy rule
    ]


def test_gitleaks_findings_never_carry_the_matched_text() -> None:
    audit = scanners.parse_gitleaks(GITLEAKS_REPORT)  # the first leak is not redacted
    assert "AKIAIOSFODNN7EXAMPLE" not in json.dumps([*audit.blockers, *audit.warnings])


def test_gitleaks_empty_report_ran_and_no_report_is_not_run() -> None:
    assert scanners.parse_gitleaks("[]").ran
    assert scanners.parse_gitleaks("[]\n").blockers == []
    for output in ("", "gitleaks: not found", "{}"):
        audit = scanners.parse_gitleaks(output)
        assert (audit.ran, audit.reason) == (False, "gitleaks produced no report")


# --- the bundled rules --------------------------------------------------------------------------


def test_the_bundled_semgrep_rules_are_well_formed_and_state_what_blocks() -> None:
    files = sorted(RULES_DIR.glob("*.yml"))
    assert [f.name for f in files] == ["javascript.yml", "python.yml"]
    ids: list[str] = []
    for file in files:
        for rule in yaml.safe_load(file.read_text(encoding="utf-8"))["rules"]:
            ids.append(rule["id"])
            assert rule["id"].startswith("aifp-"), rule["id"]
            assert rule["severity"] in {"ERROR", "WARNING"}, rule["id"]
            assert rule["metadata"]["confidence"] in {"HIGH", "MEDIUM", "LOW"}, rule["id"]
            assert rule["message"].strip(), rule["id"]
            assert rule["languages"], rule["id"]
            if rule.get("mode") == "taint":
                assert rule["pattern-sources"], rule["id"]
                assert rule["pattern-sinks"], rule["id"]
            else:
                keys = {"pattern", "patterns", "pattern-either"}
                assert len(keys.intersection(rule)) == 1, rule["id"]
            # A warning rule never claims the confidence that blocks.
            if rule["severity"] == "WARNING":
                assert rule["metadata"]["confidence"] != "HIGH", rule["id"]
    assert len(ids) == len(set(ids))
    for wanted in ("sql-string-format", "tls-verification-disabled", "jwt-hardcoded-secret"):
        assert any(wanted in i and "python" in i for i in ids)
        assert any(wanted in i and "js" in i for i in ids)


def test_the_image_pins_its_tools_and_the_wrappers_send_nothing_out() -> None:
    image = RULES_DIR.parent
    dockerfile = (image / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG SEMGREP_VERSION=1." in dockerfile
    assert "semgrep==${SEMGREP_VERSION}" in dockerfile
    assert "ARG GITLEAKS_VERSION=8." in dockerfile
    assert "sha256sum --check" in dockerfile
    semgrep = (image / "aifp-semgrep").read_text(encoding="utf-8")
    assert "--config /opt/aifp/semgrep-rules" in semgrep  # local rules, no registry
    assert "--metrics=off" in semgrep
    assert "--disable-version-check" in semgrep
    gitleaks = (image / "aifp-gitleaks").read_text(encoding="utf-8")
    assert "--redact" in gitleaks
    assert "--no-git" in gitleaks
    for wrapper in (semgrep, gitleaks):
        assert "\r" not in wrapper  # a CRLF shebang does not run


# --- the gate -----------------------------------------------------------------------------------


class Client:
    isolated = True
    egress = False

    def __init__(self, images: list[str] | None) -> None:
        self.images = images

    async def usage(self) -> dict[str, Any] | None:
        return None if self.images is None else {"status": "ok", "images": self.images}


class Sandboxes:
    def __init__(self, images: list[str] | None, outputs: dict[str, Any]) -> None:
        self.client = Client(images)
        self.outputs = outputs
        self.calls: list[dict[str, Any]] = []

    async def exec(self, ref: SandboxRef, argv: list[str], **kwargs: Any) -> tuple[Any, ExecResult]:
        self.calls.append({"argv": argv, **kwargs})
        output = self.outputs[argv[0]]
        if isinstance(output, Exception):
            raise output
        if isinstance(output, ExecResult):
            return uuid4(), output
        return uuid4(), ExecResult("exited", 0, output, "", 1200)


CLEAN = {"backend/app/main.py": b"from fastapi import FastAPI\n\napp = FastAPI()\n"}


async def security(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    sandboxes: Sandboxes | None,
    image: str | None,
    files: dict[str, bytes] | None = None,
) -> Any:
    monkeypatch.setattr(gate_runner, "_tracked_files", lambda _workdir: files or CLEAN)
    runner = GateRunner(None, sandboxes, scanner_image=image)  # type: ignore[arg-type]
    ref = SandboxRef(uuid4(), uuid4(), uuid4(), None, None, tmp_path)
    return await runner._security(tmp_path, None, None, ref, "final")


async def test_without_a_configured_image_the_scanners_are_not_run_and_nothing_else_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = Sandboxes(["python312", "scanners"], {})
    outcome = await security(tmp_path, monkeypatch, sandboxes, None)
    assert sandboxes.calls == []
    assert outcome.status == "pass"  # an installation without the image keeps its verdicts
    assert outcome.reason is None
    assert [(s["tool"], s["ran"]) for s in outcome.metrics["scanners"]] == [
        ("semgrep", False),
        ("gitleaks", False),
    ]
    assert "AIFP_SECURITY_SCANNER_IMAGE" in outcome.metrics["scanners"][0]["reason"]
    assert Settings.model_fields["security_scanner_image"].default == ""  # off by default


async def test_a_configured_image_the_host_does_not_have_is_not_run_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for images in (["python312", "node22"], None):  # not listed; the host cannot be asked
        sandboxes = Sandboxes(images, {})
        outcome = await security(tmp_path, monkeypatch, sandboxes, "scanners")
        assert sandboxes.calls == []
        assert outcome.status == "warn"  # never "pass" for code that was not scanned
        assert outcome.reason == (
            "scanners not run (semgrep: the sandbox host does not have the scanners image; "
            "gitleaks: the sandbox host does not have the scanners image)"
        )
        assert outcome.blockers == []


async def test_the_scanners_run_in_their_image_without_network_and_their_findings_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = Sandboxes(
        ["python312", "scanners"],
        {"aifp-semgrep": SEMGREP_REPORT, "aifp-gitleaks": GITLEAKS_REPORT},
    )
    outcome = await security(tmp_path, monkeypatch, sandboxes, "scanners")
    assert [c["argv"] for c in sandboxes.calls] == [["aifp-semgrep"], ["aifp-gitleaks"]]
    for call in sandboxes.calls:
        assert call["image"] == "scanners"
        assert call.get("egress") is None  # no registry profile: no network at run time
        assert (call["origin"], call["gate_type"], call["gate_scope"]) == (
            "gate",
            "security",
            "final",
        )
    assert outcome.status == "fail"
    assert sorted((b["tool"], b["rules"][0]) for b in outcome.blockers) == [
        ("gitleaks", "aws-access-token"),
        ("semgrep", "aifp-python-sql-string-format"),
    ]
    assert all(b["id"].startswith("sec-") for b in outcome.blockers)
    assert len(outcome.exec_ids) == 2  # the scans are the gate's evidence
    assert outcome.metrics["scanners"] == [
        {"tool": "semgrep", "ran": True, "reason": None, "blocking": 1, "warnings": 3},
        {"tool": "gitleaks", "ran": True, "reason": None, "blocking": 1, "warnings": 2},
    ]
    assert len(outcome.metrics["scanner_warnings"]) == 5
    # Code findings are not dependency advisories: a build's checkpoint does not soften them.
    assert soften_audit(outcome) is False
    assert outcome.status == "fail"


async def test_clean_scans_pass_and_warnings_alone_warn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean = {"aifp-semgrep": '{"results": [], "errors": []}', "aifp-gitleaks": "[]"}
    outcome = await security(tmp_path, monkeypatch, Sandboxes(["scanners"], clean), "scanners")
    assert (outcome.status, outcome.reason) == ("pass", None)
    only_warnings = {
        "aifp-semgrep": json.dumps(
            {
                "results": [
                    semgrep_result("aifp-js-eval-dynamic", "src/x.ts", 3, "WARNING", "MEDIUM")
                ]
            }
        ),
        "aifp-gitleaks": "[]",
    }
    outcome = await security(
        tmp_path, monkeypatch, Sandboxes(["scanners"], only_warnings), "scanners"
    )
    assert (outcome.status, outcome.blockers) == ("warn", [])


async def test_a_scan_that_cannot_run_is_not_run_and_never_infrastructure_trouble(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = Sandboxes(
        ["scanners"],
        {
            "aifp-semgrep": SandboxUnavailableError("the sandbox host is at capacity"),
            "aifp-gitleaks": ExecResult("timed_out", None, "", "", 600_000),
        },
    )
    outcome = await security(tmp_path, monkeypatch, sandboxes, "scanners")
    assert outcome.status == "warn"
    assert [(s["tool"], s["ran"]) for s in outcome.metrics["scanners"]] == [
        ("semgrep", False),
        ("gitleaks", False),
    ]
    assert "semgrep: its sandbox could not run it" in outcome.reason
    assert "gitleaks: the scan timed_out" in outcome.reason


async def test_the_gates_own_secret_scan_still_blocks_beside_the_scanners(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = "sk-ant-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4"
    files = {**CLEAN, "backend/app/settings.py": f'API_KEY = "{key}"\n'.encode()}
    clean = {"aifp-semgrep": '{"results": []}', "aifp-gitleaks": "[]"}
    outcome = await security(
        tmp_path, monkeypatch, Sandboxes(["scanners"], clean), "scanners", files
    )
    assert outcome.status == "fail"
    assert [b["source"] for b in outcome.blockers] == ["secret_scan"]

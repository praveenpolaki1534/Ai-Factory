"""The ``delivery/`` folder of an export (aifp.exports.delivery): its files, the readiness report,
and the export's rules applied to what it adds."""

from __future__ import annotations

import json
from typing import Any

from aifp.exports import delivery
from aifp.exports.delivery import DeliveryInputs, Skipped
from aifp.orchestrator.delivery import about_version

COMMIT = "a" * 40
CARD: dict[str, Any] = {
    "commit": COMMIT,
    "computed_at": "2026-11-20T09:30:00+00:00",
    "overall": 8.7,
    "counts": {"pass": 2, "warn": 1, "fail": 1},
    "areas": [
        {
            "key": "security",
            "label": "Security",
            "score": 7.5,
            "checks": [
                {
                    "id": "headers",
                    "label": "Security headers",
                    "status": "pass",
                    "detail": "Set on every response",
                    "fix": "",
                    "evidence": [],
                },
                {
                    "id": "rate_limit",
                    "label": "Rate limiting",
                    "status": "fail",
                    "detail": "Sign-in has no rate limit",
                    "fix": "Limit sign-in attempts per address",
                    "evidence": [{"file": "app/auth.py", "line": 12}],
                },
            ],
        },
        {
            "key": "tests",
            "label": "Tests",
            "score": 9.0,
            "checks": [
                {
                    "id": "coverage",
                    "label": "Coverage",
                    "status": "warn",
                    "detail": "71% of lines",
                    "fix": "Test the services",
                    "evidence": [],
                },
            ],
        },
    ],
}
DEMO: dict[str, Any] = {
    "recorded_at": "2026-11-20T09:00:00+00:00",
    "commit": COMMIT,
    "tests": [
        {
            "story": "REQ-0016",
            "title": "Drag a card to another column",
            "status": "pass",
            "video": "001.webm",
            "steps": [{"text": "Open the board", "shot": "001-01.png"}, {"text": "Drag"}],
        },
        {
            "story": "REQ-0017",
            "title": "Archive a card",
            "status": "fail",
            "video": "002.webm",
            "shot": "002.png",
            "steps": [],
        },
        {"story": "", "title": "Evil", "status": "pass", "video": "../../secrets.webm"},
    ],
}
MEDIA = {name: f"key/{name}" for name in ("001.webm", "001-01.png", "002.webm", "002.png")}


def inputs(**overrides: Any) -> DeliveryInputs:
    values: dict[str, Any] = {
        "run_no": 4,
        "demo_run_no": 4,
        "demo": DEMO,
        "media": MEDIA,
        "scorecard": CARD,
        "readiness": {
            "status": "met",
            "reason": "8.7 meets the target of 8.5",
            "target": 8.5,
            "max_rounds": 1,
            "rounds": [{"round": 0, "run_no": 4, "version_no": 2, "score": 8.7}],
        },
        "target": 8.5,
    }
    values.update(overrides)
    return DeliveryInputs(**values)


def test_the_demo_files_are_named_after_their_stories_screenshots_first() -> None:
    files = delivery.media_files(inputs(), "delivery")
    assert [(f.path, f.key, f.kind) for f in files] == [
        ("delivery/demos/001-req-0016/step-01.png", "key/001-01.png", "screenshot"),
        ("delivery/demos/002-req-0017/step-01.png", "key/002.png", "screenshot"),
        ("delivery/demos/001-req-0016.webm", "key/001.webm", "video"),
        ("delivery/demos/002-req-0017.webm", "key/002.webm", "video"),
    ]  # a name the recorder never gives (a path) is never followed


def test_the_readiness_report_lists_every_check_with_its_findings() -> None:
    report = delivery.readiness_markdown(inputs(), version_no=2, commit=COMMIT)
    assert report.startswith("# Production readiness\n")
    assert "- **Score: 8.7 / 10**" in report
    assert "- Target before delivery: 8.5 (met)" in report
    assert "- Checks: 2 pass, 1 warn, 1 fail" in report
    assert "Status: **met** (8.7 meets the target of 8.5)" in report
    assert "| 0 | #4 | 2 | 8.7 |" in report
    assert "### Security: 7.5 / 10" in report
    assert "- **PASS** Security headers: Set on every response" in report
    assert "- **FAIL** Rate limiting: Sign-in has no rate limit" in report
    assert "  - Fix: Limit sign-in attempts per address" in report
    assert "  - Where: `app/auth.py:12`" in report
    assert "- **WARN** Coverage: 71% of lines" in report

    bare = delivery.readiness_markdown(
        inputs(scorecard=None, readiness=None), version_no=2, commit=COMMIT
    )
    assert "could not be computed" in bare
    assert "No automatic readiness review is on record" in bare


def test_the_readme_says_what_is_there_and_what_was_left_out() -> None:
    files = delivery.media_files(inputs(), "delivery")
    skipped = [Skipped("delivery/demos/002-req-0017.webm", "80.0 MB, over the 64.0 MB limit")]
    texts = dict(
        delivery.text_files(
            inputs(),
            version_no=2,
            commit=COMMIT,
            root="delivery",
            included=[f for f in files if f.path != skipped[0].path],
            skipped=skipped,
        )
    )
    assert list(texts) == [
        "delivery/README.md",
        "delivery/READINESS.md",
        "delivery/readiness/scorecard.json",
        "delivery/readiness/review.json",
    ]
    readme = texts["delivery/README.md"].decode()
    assert "built by run #4" in readme
    assert (
        "- REQ-0016: Drag a card to another column (passed): video "
        "`demos/001-req-0016.webm`, 1 screenshot in `demos/001-req-0016/`"
    ) in readme
    assert "- REQ-0017: Archive a card (did not pass): 1 screenshot" in readme
    assert "## Left out" in readme
    assert "`delivery/demos/002-req-0017.webm`: 80.0 MB, over the 64.0 MB limit" in readme
    assert json.loads(texts["delivery/readiness/scorecard.json"])["overall"] == 8.7


def test_a_report_the_secret_scan_matches_is_left_out() -> None:
    leaky = {
        **CARD,
        "areas": [
            {
                "label": "Config",
                "score": 5,
                "checks": [
                    {
                        "label": "Key",
                        "status": "fail",
                        "detail": "AKIAIOSFODNN7EXAMPLE found in settings",
                    }
                ],
            }
        ],
    }
    skipped: list[Skipped] = []
    texts = dict(
        delivery.text_files(
            inputs(scorecard=leaky, demo=None, media={}),
            version_no=2,
            commit=COMMIT,
            root="delivery",
            included=[],
            skipped=skipped,
        )
    )
    assert "delivery/READINESS.md" not in texts
    assert "delivery/readiness/scorecard.json" not in texts
    assert {s.path for s in skipped} == {
        "delivery/READINESS.md",
        "delivery/readiness/scorecard.json",
    }
    assert all("secret scan" in s.reason for s in skipped)
    readme = texts["delivery/README.md"].decode()
    assert "No demo was recorded for this version" in readme
    assert "`delivery/READINESS.md`: left out: the secret scan matched" in readme


def test_code_with_its_own_delivery_folder_keeps_it() -> None:
    assert delivery.root_for(["app/main.py", "delivery.md"]) == "delivery"
    assert delivery.root_for(["app/main.py", "delivery/notes.md"]) == "aif-delivery"


def test_the_readiness_review_is_kept_only_when_it_is_about_this_version() -> None:
    state = {"origin_run_id": "r1", "rounds": [{"commit": COMMIT, "run_id": "r1"}]}
    assert about_version(state, COMMIT, []) is state
    assert about_version({"origin_run_id": "r9", "rounds": []}, COMMIT, []) is None
    assert about_version(None, COMMIT, []) is None

"""The ``delivery/`` folder of an export: the proof that travels with the code (04 §10.8).

A source ZIP carries the code of a validated checkpoint. With ``include_delivery`` (on by
default) it also carries what showed that the code works, for the run that produced the
exported version:

- the **phase demo** recorded by the story tests in a browser (:mod:`aifp.gates.e2e`): one video
  clip per user story and the screenshot of each step, named after the story;
- the **release report** (G-17, :mod:`aifp.exports.release_report`): ``RELEASE_REPORT.md``
  and its JSON twin, what the version's final check established: the verdict and the rule that
  decided it, every gate with what it proved, the stories verified in a browser, the open
  review and security findings, and what was not checked. Recorded when the final checkpoint
  ran; a version that never had one (a sprint's checkpoint, an older delivery) has none, and
  the README says so;
- the **production readiness report**: ``READINESS.md`` with the score, the target, the
  automatic review's rounds and every check with its result (pass, warn or fail) and findings,
  plus the raw scorecard and review state as JSON;
- ``README.md``: what the folder holds, story by story, and what was left out and why.

The export's rules hold for this folder too: every text file is scanned with the credential
rules and left out when one fires; a path the rules exclude is never written; a clip or
screenshot larger than :data:`MAX_MEDIA_FILE_BYTES`, or past the folder's share of the export
(:data:`MAX_DELIVERY_BYTES`), is skipped and the README says so. A folder that cannot be built
never fails the export: the code is what was asked for.

This module renders; the worker gathers the inputs (:class:`DeliveryInputs`) through a service
(:mod:`aifp.orchestrator.delivery`), since the demos, scorecards and readiness loop live in
layers above the exports.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from aifp.exports import release_report, rules

ROOT = "delivery"
# Used instead when the exported code has a folder of that name of its own.
FALLBACK_ROOT = "aif-delivery"
MAX_MEDIA_FILE_BYTES = 64 * 1024 * 1024
MAX_DELIVERY_BYTES = 192 * 1024 * 1024
# The names the demo recorder gives its files (aifp.api.v1.demos.FILE_NAME).
MEDIA_NAME = re.compile(r"^[0-9]{3}(?:-[0-9]{2})?\.(webm|png)$")
_SLUG = re.compile(r"[^a-z0-9]+")
MAX_EVIDENCE = 8


@dataclass(frozen=True, slots=True)
class DeliveryInputs:
    """What the worker found for an exported version (any part may be missing)."""

    run_no: int | None = None
    # The run whose demo was recorded: the producing run, or the build a fix run came from.
    demo_run_no: int | None = None
    demo: Mapping[str, Any] | None = None  # the demo's manifest
    media: Mapping[str, str] = field(default_factory=dict)  # file name -> object-store key
    scorecard: Mapping[str, Any] | None = None
    readiness: Mapping[str, Any] | None = None  # the readiness loop's state, for this version
    target: float = 8.5
    # The release report recorded at the version's final check (None when it had none).
    release_report: Mapping[str, Any] | None = None
    # More documents for the folder, as (path under it, text): the approved transformation
    # dossier, its requirements document and prototype (18 §4.9).
    documents: Sequence[tuple[str, str]] = ()


@dataclass(frozen=True, slots=True)
class MediaFile:
    """A clip or screenshot to copy into the folder, if it fits."""

    path: str  # in the ZIP
    key: str  # in the object store
    kind: str  # "video" or "screenshot"
    story: str


@dataclass(slots=True)
class Skipped:
    path: str
    reason: str


def root_for(paths: Sequence[str]) -> str:
    """``delivery``, unless the exported code already has a folder of that name."""
    taken = any(p == ROOT or p.startswith(f"{ROOT}/") for p in paths)
    return FALLBACK_ROOT if taken else ROOT


def _slug(text: str, limit: int = 40) -> str:
    return _SLUG.sub("-", text.lower()).strip("-")[:limit].strip("-") or "story"


def _tests(demo: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    return [t for t in (demo or {}).get("tests") or [] if isinstance(t, Mapping)]


def media_files(inputs: DeliveryInputs, root: str) -> list[MediaFile]:
    """Every clip and screenshot of the demo, with its place in the folder: screenshots first
    (small, and each one a step's proof), then the clips, in the stories' order."""
    shots: list[MediaFile] = []
    clips: list[MediaFile] = []
    for n, test in enumerate(_tests(inputs.demo), start=1):
        story = str(test.get("story") or "")
        base = f"{n:03d}-{_slug(story or str(test.get('title') or test.get('test') or ''))}"
        video = test.get("video")
        if isinstance(video, str) and MEDIA_NAME.match(video) and video in inputs.media:
            clips.append(
                MediaFile(f"{root}/demos/{base}.webm", inputs.media[video], "video", story)
            )
        names = [s.get("shot") for s in test.get("steps") or [] if isinstance(s, Mapping)]
        names.append(test.get("shot"))
        for step, name in enumerate(dict.fromkeys(n for n in names if isinstance(n, str)), start=1):
            if MEDIA_NAME.match(name) and name in inputs.media:
                shots.append(
                    MediaFile(
                        f"{root}/demos/{base}/step-{step:02d}.png",
                        inputs.media[name],
                        "screenshot",
                        story,
                    )
                )
    return [*shots, *clips]


def _mark(status: Any) -> str:
    return {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}.get(str(status), str(status).upper())


def _one_line(text: Any) -> str:
    return " ".join(str(text or "").split())


def readiness_markdown(inputs: DeliveryInputs, *, version_no: int, commit: str) -> str:
    """``READINESS.md``: the score against the target, the review's rounds, and every check."""
    card = inputs.scorecard or {}
    lines = ["# Production readiness", ""]
    lines.append(f"Version {version_no} (commit `{commit[:12]}`).")
    lines.append("")
    if not card:
        lines += [
            "The scorecard of this version could not be computed, so no score is given.",
            "",
        ]
    else:
        overall = card.get("overall")
        met = isinstance(overall, int | float) and float(overall) >= inputs.target
        when = str(card.get("computed_at") or "")[:16].replace("T", " ")
        lines += [
            f"- **Score: {overall} / 10**",
            f"- Target before delivery: {inputs.target} ({'met' if met else 'not met'})",
            f"- Scored: {when} UTC" if when else "- Scored: unknown",
        ]
        counts = card.get("counts") or {}
        if isinstance(counts, Mapping) and counts:
            lines.append(
                "- Checks: "
                + ", ".join(f"{counts.get(k, 0)} {k}" for k in ("pass", "warn", "fail"))
            )
        lines.append("")
    state = inputs.readiness
    lines += ["## Readiness review", ""]
    if not state:
        lines += [
            "No automatic readiness review is on record for this version (it was delivered "
            "before the review existed, or a later delivery's review replaced it).",
            "",
        ]
    else:
        reason = _one_line(state.get("reason"))
        lines.append(
            f"Status: **{state.get('status')}**" + (f" ({reason})" if reason else "") + ". "
            f"Target {state.get('target')}, at most {state.get('max_rounds')} fix round(s)."
        )
        rounds = [r for r in state.get("rounds") or [] if isinstance(r, Mapping)]
        if rounds:
            lines += ["", "| Round | Run | Version | Score |", "|---|---|---|---|"]
            for r in rounds:
                run = f"#{r['run_no']}" if r.get("run_no") is not None else "-"
                version = r.get("version_no") if r.get("version_no") is not None else "-"
                lines.append(f"| {r.get('round')} | {run} | {version} | {r.get('score')} |")
        lines.append("")
    areas = [a for a in card.get("areas") or [] if isinstance(a, Mapping)]
    if areas:
        lines += ["## Checks", ""]
    for area in areas:
        lines += [f"### {area.get('label')}: {area.get('score')} / 10", ""]
        for check in area.get("checks") or []:
            if not isinstance(check, Mapping):
                continue
            entry = f"- **{_mark(check.get('status'))}** {_one_line(check.get('label'))}"
            detail = _one_line(check.get("detail"))
            if detail:
                entry += f": {detail}"
            lines.append(entry)
            if check.get("status") != "pass":
                if _one_line(check.get("fix")):
                    lines.append(f"  - Fix: {_one_line(check.get('fix'))}")
                evidence = [e for e in check.get("evidence") or [] if isinstance(e, Mapping)]
                if evidence:
                    places = [
                        f"`{e.get('file')}:{e.get('line')}`"
                        if e.get("line")
                        else f"`{e.get('file')}`"
                        for e in evidence[:MAX_EVIDENCE]
                    ]
                    more = len(evidence) - len(places)
                    lines.append(
                        "  - Where: " + ", ".join(places) + (f", and {more} more" if more else "")
                    )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def readme_markdown(
    inputs: DeliveryInputs,
    *,
    version_no: int,
    commit: str,
    included: Sequence[MediaFile],
    skipped: Sequence[Skipped],
    root: str,
) -> str:
    """``README.md``: what the folder holds, story by story, and what was left out and why."""
    lines = [
        "# Delivery",
        "",
        f"The proof that comes with version {version_no} (commit `{commit[:12]}`)"
        + (f", built by run #{inputs.run_no}" if inputs.run_no is not None else "")
        + ".",
        "",
    ]
    if inputs.release_report:
        verdict = (inputs.release_report.get("verdict") or {}).get("label")
        lines += [
            f"- `{release_report.MD_NAME}`: what the final check established"
            + (f" (verdict: {_one_line(verdict)})" if verdict else "")
            + ", gate by gate, and what was not checked",
            f"- `{release_report.JSON_NAME}`: the same, as data",
        ]
    lines += [
        "- `READINESS.md`: the production readiness score, the target and every check",
        "- `readiness/scorecard.json`, `readiness/review.json`: the same, as data",
    ]
    tests = _tests(inputs.demo)
    if tests:
        lines.append("- `demos/`: the phase demo, a video per user story and its step screenshots")
    if not inputs.release_report:
        lines += [
            "",
            "No release report is on record for this version: it is written when a run's final "
            "checkpoint is checked, and this version did not come from one (or came from one "
            "before the report existed).",
        ]
    lines += ["", "## Phase demo", ""]
    if not tests:
        lines += [
            "No demo was recorded for this version: its stories were not walked through in a "
            "browser at its final check.",
            "",
        ]
    else:
        demo = inputs.demo or {}
        recorded = str(demo.get("recorded_at") or "")[:16].replace("T", " ")
        lines.append(
            f"Recorded by run #{inputs.demo_run_no}"
            + (f" on {recorded} UTC" if recorded else "")
            + (f" at commit `{str(demo.get('commit'))[:12]}`" if demo.get("commit") else "")
            + "."
        )
        lines.append("")
        by_story: dict[str, list[MediaFile]] = {}
        for media in included:
            by_story.setdefault(media.path.split("/")[2].split(".")[0], []).append(media)
        for n, test in enumerate(tests, start=1):
            story = str(test.get("story") or "")
            title = _one_line(test.get("title") or test.get("test"))
            result = "passed" if test.get("status") == "pass" else "did not pass"
            base = f"{n:03d}-{_slug(story or title)}"
            files = by_story.get(base, [])
            video = next((f for f in files if f.kind == "video"), None)
            shots = sum(1 for f in files if f.kind == "screenshot")
            entry = f"- {story + ': ' if story else ''}{title} ({result})"
            parts = []
            if video is not None:
                parts.append(f"video `{video.path[len(root) + 1 :]}`")
            if shots:
                parts.append(f"{shots} screenshot{'s' if shots != 1 else ''} in `demos/{base}/`")
            lines.append(entry + (": " + ", ".join(parts) if parts else ""))
        lines.append("")
    if inputs.documents:
        lines += [
            "## Transformation",
            "",
            "What was studied and approved before this version was built:",
            "",
            *(f"- `{path}`" for path, _ in inputs.documents),
            "",
        ]
    if skipped:
        lines += ["## Left out", ""]
        for item in skipped:
            lines.append(f"- `{item.path}`: {item.reason}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def text_files(
    inputs: DeliveryInputs,
    *,
    version_no: int,
    commit: str,
    root: str,
    included: Sequence[MediaFile],
    skipped: list[Skipped],
) -> list[tuple[str, bytes]]:
    """The folder's text files, each scanned with the export's credential rules: one a rule
    fires on is left out (and named in the README, which is scanned last)."""
    candidates: list[tuple[str, str]] = []
    if inputs.release_report:
        # The report as it was recorded, with the version it became (not known at the check).
        report = {**inputs.release_report, "version_no": version_no}
        candidates += [
            (f"{root}/{release_report.MD_NAME}", release_report.markdown(report)),
            (
                f"{root}/{release_report.JSON_NAME}",
                json.dumps(report, indent=2, sort_keys=True) + "\n",
            ),
        ]
    candidates += [
        (
            f"{root}/READINESS.md",
            readiness_markdown(inputs, version_no=version_no, commit=commit),
        ),
        (
            f"{root}/readiness/scorecard.json",
            json.dumps(inputs.scorecard or {}, indent=2, sort_keys=True) + "\n",
        ),
        (
            f"{root}/readiness/review.json",
            json.dumps(inputs.readiness or {}, indent=2, sort_keys=True) + "\n",
        ),
    ]
    candidates += [(f"{root}/{path}", text) for path, text in inputs.documents]
    files: list[tuple[str, bytes]] = []
    for path, text in candidates:
        content = text.encode("utf-8")
        reason = _refused(path, content)
        if reason is None:
            files.append((path, content))
        else:
            skipped.append(Skipped(path, reason))
    readme = readme_markdown(
        inputs,
        version_no=version_no,
        commit=commit,
        included=included,
        skipped=skipped,
        root=root,
    ).encode("utf-8")
    if _refused(f"{root}/README.md", readme) is None:
        files.insert(0, (f"{root}/README.md", readme))
    return files


def _refused(path: str, content: bytes) -> str | None:
    """Why the export's rules keep a generated file out, or None."""
    excluded = rules.exclusion(path, rules.Options())
    if excluded is not None:
        return f"left out by the export's rules ({excluded.replace('_', ' ')})"
    reason, fired = rules.scan(path, content)
    if reason is not None:
        return f"left out by the export's rules ({reason.replace('_', ' ')})"
    if fired:
        return "left out: the secret scan matched " + ", ".join(fired)
    return None


def megabytes(size: int) -> str:
    if size < 1024 * 1024:
        return f"{max(1, round(size / 1024))} KB"
    return f"{size / (1024 * 1024):.1f} MB"

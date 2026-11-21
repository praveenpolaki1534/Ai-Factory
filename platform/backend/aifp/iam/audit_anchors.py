"""Audit chain anchors outside the database (09 SC-43; P10 slice 9).

The hash chains (:mod:`aifp.iam.audit_chain`) show an entry edited, removed or inserted, but not
a chain rewritten as a whole together with its head: someone who controls the database can
recompute every hash. An anchor closes that: once a day the worker writes every chain's head
(``seq`` and ``hash``) to the object store, at a key named by the day, and never overwrites one.
Each daily check then compares the database against the anchors of the last ``LOOKBACK_DAYS``:

- the entry an anchor names must still be there with the anchored hash (``anchor_mismatch``
  otherwise); since every hash covers all before it, this also covers every earlier entry;
- a chain an anchor names must still exist (``chain_missing``), reach the anchored entry
  (``truncated``) and keep it (``entry_missing``);
- an anchored entry retention has since removed (:mod:`aifp.iam.audit_retention`) is checked
  against the chain's base when it is the base, and is otherwise counted as ``pruned``;
- an anchor that cannot be read is a finding (``anchor_unreadable``); a day with no anchor (the
  worker did not run) is counted, not reported.

A rewrite is found if it happened before the newest anchor in the window; one made since then is
found by the next day's check against today's anchor. The anchor is only as independent as the
object store: the bucket should keep objects write-once (S3 Object Lock, MinIO retention) and its
credentials should not let a database owner delete them (12, the operator's step).

Anchors live at ``objects/<nil>/<nil>/audit-anchors/<day>.json``, beside the nil chain's
retention exports; no organization's purge removes them.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.objectstore import ObjectStore, project_key
from aifp.iam.audit_chain import NIL

LOOKBACK_DAYS = 7
MAX_ANCHOR_BYTES = 32 * 1024 * 1024
VERSION = 1


def anchor_key(day: date) -> str:
    return project_key(NIL, NIL, "audit-anchors", f"{day.isoformat()}.json")


async def heads(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """Every chain's head: ``{chain_key: {"seq", "hash"}}`` (hex hash)."""
    rows = await session.execute(
        text(
            "SELECT chain_key, seq, encode(hash, 'hex') AS hash FROM audit_chain_heads "
            "WHERE seq > 0 AND hash IS NOT NULL ORDER BY chain_key"
        )
    )
    return {str(r.chain_key): {"seq": int(r.seq), "hash": str(r.hash)} for r in rows}


def _temp_file(folder: Path, data: bytes) -> Path:
    with tempfile.NamedTemporaryFile("wb", dir=folder, suffix=".json", delete=False) as tmp:
        tmp.write(data)
        return Path(tmp.name)


async def write_anchor(
    session: AsyncSession, store: ObjectStore, *, day: date, workdir: Path | None = None
) -> bool:
    """Today's anchor, unless one for the day exists (never overwritten). True when written."""
    key = anchor_key(day)
    if await store.exists(key):
        return False
    body = {
        "version": VERSION,
        "day": day.isoformat(),
        "taken_at": datetime.now(UTC).isoformat(),
        "chains": await heads(session),
    }
    data = json.dumps(body, sort_keys=True).encode("utf-8")
    path = await asyncio.to_thread(_temp_file, workdir or Path(tempfile.gettempdir()), data)
    try:
        await store.put_file(key, path, content_type="application/json")
    finally:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    return True


@dataclass(slots=True)
class AnchorReport:
    anchors: list[str] = field(default_factory=list)  # the days checked
    days_without: int = 0
    chains_checked: int = 0
    pruned: int = 0
    findings: list[dict[str, Any]] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {
            "anchors": self.anchors,
            "days_without_anchor": self.days_without,
            "chains_checked": self.chains_checked,
            "pruned": self.pruned,
            "problems": len(self.findings),
        }


def _finding(day: str, chain_key: str, seq: int, problem: str, detail: str) -> dict[str, Any]:
    return {
        "anchor": day,
        "chain_key": chain_key,
        "chain_seq": seq,
        "problem": problem,
        "detail": detail,
    }


async def _read(store: ObjectStore, key: str) -> dict[str, Any] | None:
    raw = await store.read_head(key, MAX_ANCHOR_BYTES)
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(body, dict) or not isinstance(body.get("chains"), dict):
        return None
    return body


def _anchored(chains: dict[str, Any]) -> list[tuple[UUID, int, str]] | None:
    try:
        return [
            (UUID(key), int(head["seq"]), str(head["hash"]).lower()) for key, head in chains.items()
        ]
    except (KeyError, TypeError, ValueError):
        return None


async def _check(
    session: AsyncSession, report: AnchorReport, day: str, anchored: list[tuple[UUID, int, str]]
) -> None:
    if not anchored:
        return
    rows = await session.execute(
        text(
            "SELECT a.k AS chain_key, a.s AS seq, a.h AS anchored, "
            "encode(l.hash, 'hex') AS entry_hash, h.seq AS head_seq, h.base_seq, "
            "encode(h.base_hash, 'hex') AS base_hash "
            "FROM unnest(CAST(:keys AS uuid[]), CAST(:seqs AS bigint[]), CAST(:hashes AS text[])) "
            "AS a(k, s, h) "
            "LEFT JOIN audit_logs l ON l.chain_key = a.k AND l.chain_seq = a.s "
            "LEFT JOIN audit_chain_heads h ON h.chain_key = a.k ORDER BY a.k"
        ),
        {
            "keys": [k for k, _, _ in anchored],
            "seqs": [s for _, s, _ in anchored],
            "hashes": [h for _, _, h in anchored],
        },
    )
    for r in rows:
        report.chains_checked += 1
        key, seq = str(r.chain_key), int(r.seq)
        if r.entry_hash is not None:
            if r.entry_hash != r.anchored:
                report.findings.append(
                    _finding(
                        day, key, seq, "anchor_mismatch", "the entry's hash is not the anchored one"
                    )
                )
        elif r.head_seq is None:
            report.findings.append(_finding(day, key, seq, "chain_missing", "the chain is gone"))
        elif r.base_seq is not None and seq == int(r.base_seq):
            if r.base_hash != r.anchored:
                report.findings.append(
                    _finding(
                        day,
                        key,
                        seq,
                        "anchor_mismatch",
                        "the chain's base is not the anchored entry",
                    )
                )
        elif r.base_seq is not None and seq < int(r.base_seq):
            report.pruned += 1
        elif int(r.head_seq) < seq:
            report.findings.append(
                _finding(day, key, seq, "truncated", f"the chain ends at {r.head_seq}")
            )
        else:
            report.findings.append(
                _finding(day, key, seq, "entry_missing", "the anchored entry is gone")
            )


async def verify(session: AsyncSession, store: ObjectStore, *, today: date) -> AnchorReport:
    """Check the chains against the anchors of today and the last ``LOOKBACK_DAYS``."""
    report = AnchorReport()
    for back in range(LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        key = anchor_key(day)
        if not await store.exists(key):
            if back:  # today's may simply not be written yet
                report.days_without += 1
            continue
        body = await _read(store, key)
        anchored = _anchored(body["chains"]) if body is not None else None
        if anchored is None:
            report.findings.append(
                _finding(day.isoformat(), "", 0, "anchor_unreadable", "the anchor is not valid")
            )
            continue
        report.anchors.append(day.isoformat())
        await _check(session, report, day.isoformat(), anchored)
    return report

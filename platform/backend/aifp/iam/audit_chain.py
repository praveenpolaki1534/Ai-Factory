"""Verifying the audit log's hash chains (09 SC-43 [P8], T-D3; P8 slice 12; migration 0032).

Each chain (one per organization, and the nil chain for entries without one) is read in
``chain_seq`` order and checked:

- the numbers run 1, 2, 3, ... with none missing (``missing``) or repeated; a chain pruned by
  retention (:mod:`aifp.iam.audit_retention`) starts after its base, linked to its hash;
- each entry's ``prev_hash`` is the previous entry's ``hash`` (``broken_link``): an entry
  deleted, inserted or moved breaks the chain there;
- each entry's ``hash`` is ``sha256(prev_hash || audit_entry_content(entry))`` recomputed by
  the database's own function (``altered``): an entry edited afterwards shows. Entries the
  organization purge anonymised (``details.anonymised``) are exempt from this one check, as their
  content was changed on purpose; their links still are checked;
- the chain's head (``audit_chain_heads``) names its last entry (``head_mismatch``): entries
  deleted from the end show.

Run as ``aifp_system``, which reads every chain (``python -m aifp.manage audit-verify``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

NIL = UUID(int=0)
BATCH = 5000


@dataclass(frozen=True, slots=True)
class ChainBreak:
    chain_key: UUID
    chain_seq: int
    problem: str  # missing | broken_link | altered | head_mismatch
    detail: str


@dataclass(slots=True)
class ChainReport:
    chain_key: UUID
    entries: int = 0
    anonymised: int = 0
    breaks: list[ChainBreak] = field(default_factory=list)

    @property
    def intact(self) -> bool:
        return not self.breaks


async def chain_keys(session: AsyncSession) -> list[UUID]:
    rows = await session.execute(
        text(
            "SELECT chain_key FROM audit_chain_heads UNION "
            "SELECT DISTINCT chain_key FROM audit_logs ORDER BY 1"
        )
    )
    return [UUID(str(key)) for (key,) in rows]


async def verify_chain(session: AsyncSession, chain_key: UUID) -> ChainReport:
    report = ChainReport(chain_key)
    # A chain pruned by retention starts after its base, linked to the last entry removed.
    base = (
        await session.execute(
            text("SELECT base_seq, base_hash FROM audit_chain_heads WHERE chain_key = :k"),
            {"k": chain_key},
        )
    ).one_or_none()
    after = int(base.base_seq) if base is not None else 0
    expected_seq = after + 1
    previous: bytes | None = bytes(base.base_hash) if base is not None and base.base_hash else None
    while True:
        rows = (
            await session.execute(
                text(
                    "SELECT a.chain_seq, a.prev_hash, a.hash, "
                    "sha256(COALESCE(a.prev_hash, ''::bytea) || audit_entry_content(a)) AS digest, "
                    "a.details ? 'anonymised' AS anonymised FROM audit_logs a "
                    "WHERE a.chain_key = :k AND a.chain_seq > :after ORDER BY a.chain_seq LIMIT :n"
                ),
                {"k": chain_key, "after": after, "n": BATCH},
            )
        ).all()
        for row in rows:
            seq = int(row.chain_seq)
            stored = bytes(row.hash)
            if seq != expected_seq:
                report.breaks.append(
                    ChainBreak(chain_key, seq, "missing", f"entry {expected_seq} to {seq - 1}")
                )
            link = bytes(row.prev_hash) if row.prev_hash is not None else None
            if link != previous:
                report.breaks.append(
                    ChainBreak(chain_key, seq, "broken_link", "prev_hash is not the entry before")
                )
            if row.anonymised:
                report.anonymised += 1
            elif bytes(row.digest) != stored:
                report.breaks.append(
                    ChainBreak(chain_key, seq, "altered", "the content does not match its hash")
                )
            report.entries += 1
            previous, expected_seq, after = stored, seq + 1, seq
        if len(rows) < BATCH:
            break
    head = (
        await session.execute(
            text("SELECT seq, hash FROM audit_chain_heads WHERE chain_key = :k"), {"k": chain_key}
        )
    ).one_or_none()
    last = expected_seq - 1
    if head is None:
        if report.entries:
            report.breaks.append(ChainBreak(chain_key, last, "head_mismatch", "no head"))
    elif int(head.seq) != last or (bytes(head.hash) if head.hash else None) != previous:
        report.breaks.append(
            ChainBreak(
                chain_key,
                int(head.seq),
                "head_mismatch",
                f"the head is at {head.seq}, the last entry {last}",
            )
        )
    return report


async def verify_all(session: AsyncSession) -> list[ChainReport]:
    return [await verify_chain(session, key) for key in await chain_keys(session)]


async def head_of(session: AsyncSession, chain_key: UUID) -> dict[str, object] | None:
    """A chain's head, to record where it ended (the organization purge's anchor)."""
    head = (
        await session.execute(
            text(
                "SELECT seq, encode(hash, 'hex') AS hash FROM audit_chain_heads "
                "WHERE chain_key = :k"
            ),
            {"k": chain_key},
        )
    ).one_or_none()
    return {"seq": int(head.seq), "hash": head.hash} if head is not None else None

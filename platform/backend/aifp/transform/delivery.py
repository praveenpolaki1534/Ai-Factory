"""The approved dossier's documents for an export's ``delivery/`` folder (18 §4.9, FR-TRN-16).

The worker's ``transformation_documents`` service: what the client approved travels with the
code it led to. Everything is rendered from the items as they are now, so it is the approved
record, not a copy that could drift. A project without an approved dossier adds nothing.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.objectstore import ObjectStore, ObjectStoreError
from aifp.transform import approval, facts, prd, prototype, render, store

FOLDER = "transformation"


async def documents(
    session: AsyncSession, objects: ObjectStore | None, org_id: UUID, project_id: UUID
) -> list[tuple[str, str]]:
    """``(path under the delivery folder, text)`` for the project's approved dossier."""
    dossier = await store.approved(session, project_id)
    if dossier is None:
        return []
    items = await store.items(session, dossier.id)
    name = str(
        await session.scalar(text("SELECT name FROM projects WHERE id = :p"), {"p": project_id})
        or "the application"
    )
    out = [
        (f"{FOLDER}/APPROVAL.md", approval.approval_markdown(dossier, items, project=name)),
        (f"{FOLDER}/DOSSIER.md", render.dossier_markdown(dossier, items, project=name)),
    ]
    if "requirements" in dossier.sections:
        out.append((f"{FOLDER}/PRD.md", prd.render(dossier, items, project=name)))
    if "roadmap" in dossier.sections:
        roadmap = [i for i in items if i.section == "roadmap"]
        out.append((f"{FOLDER}/ROADMAP.md", render.section_markdown("roadmap", roadmap)))
    if "prototype" in dossier.sections and objects is not None:
        try:
            found = await facts.stored(objects, org_id, project_id, dossier.commit_sha)
        except (ObjectStoreError, OSError):
            found = None
        if found is not None:
            base = prototype.current(found)
            changes = [i for i in items if i.kind == "screen_change"]
            out += [
                (
                    f"{FOLDER}/prototype-as-it-is.html",
                    prototype.page(
                        base, title=name, layout="sidebar",
                        banner="The application as it is: its structure read from the code.",
                    ),
                ),
                (
                    f"{FOLDER}/prototype-proposed.html",
                    prototype.page(
                        prototype.proposed(base, changes), title=name, layout="sidebar",
                        banner="Proposed: a prototype with made-up sample data.",
                    ),
                ),
            ]  # fmt: skip
    return out

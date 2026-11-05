"""Document uploads end to end (13 §2.7, 09 SC-21/SC-24, roadmap E1.5 and P1 exit criterion 1)."""

from __future__ import annotations

import io
import struct
import zipfile
import zlib
from typing import Any
from uuid import UUID

from aifp.documents import service
from aifp.documents.service import ReceivedFile, UploadLimits
from aifp.main_api import create_app
from tests.integration.conftest import ApiUser, Users, add_org_member, make_settings, owner_sql

PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"
MARKDOWN = b"# Shop PRD\n\nCustomers add items to a cart.\n"


def _png(width: int = 32, height: int = 32) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", len(ihdr))
        + chunk
        + struct.pack(">I", zlib.crc32(chunk))
        + b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def _zip(entries: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


async def _project(user: ApiUser, name: str = "Docs", **extra: Any) -> str:
    response = await user.post("/api/v1/projects", json={"name": name, "mode": "build", **extra})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def _upload(
    user: ApiUser,
    project_id: str,
    files: list[tuple[str, bytes, str]],
    hints: list[str] | None = None,
) -> Any:
    return await user.post(
        f"/api/v1/projects/{project_id}/documents",
        files=[("files", (name, data, ctype)) for name, data, ctype in files],
        data={"doc_kind": hints} if hints else None,
    )


async def test_three_files_are_stored_listed_and_downloadable(
    users: Users, db_urls: tuple[str, str]
) -> None:
    alice = await users.register("alice@docs.test", "Docs Inc")
    pid = await _project(alice)
    response = await _upload(
        alice,
        pid,
        [
            ("PRD.md", MARKDOWN, "text/markdown"),
            ("spec.pdf", PDF, "application/pdf"),
            ("screen.png", _png(), "image/png"),
        ],
        hints=["prd", "", "screenshot"],
    )
    assert response.status_code == 202, response.text
    items = response.json()["items"]
    assert [i["status"] for i in items] == ["uploaded"] * 3
    assert [i["doc_kind"] for i in items] == ["prd", "other", "screenshot"]
    assert items[2]["metadata"] == {"category": "image", "width": 32, "height": 32}
    assert items[0]["uploaded_by"]["display_name"] == "alice"

    listed = (await alice.get(f"/api/v1/projects/{pid}/documents")).json()
    assert {d["filename"] for d in listed["items"]} == {"PRD.md", "spec.pdf", "screen.png"}
    assert (await alice.get(f"/api/v1/projects/{pid}")).json()["stats"] == {"documents": 3}

    download = await alice.get(f"/api/v1/projects/{pid}/documents/{items[1]['id']}/download")
    assert download.status_code == 200
    assert download.content == PDF
    assert download.headers["content-disposition"].startswith('attachment; filename="spec.pdf"')
    assert download.headers["x-content-type-options"] == "nosniff"

    # Each stored file produced one event and one queued ingestion job (extraction lands in P4).
    events = await owner_sql(
        db_urls[1],
        "SELECT type, payload->>'filename' FROM run_events WHERE project_id = :p ORDER BY id",
        {"p": pid},
    )
    assert events == [
        ("document.uploaded", "PRD.md"),
        ("document.uploaded", "spec.pdf"),
        ("document.uploaded", "screen.png"),
    ]
    jobs = await owner_sql(
        db_urls[1],
        "SELECT job_type, queue, status FROM jobs WHERE organization_id = :o",
        {"o": alice.org["id"]},
    )
    assert jobs == [("ingest_document", "ingestion", "queued")] * 3
    audit = await owner_sql(
        db_urls[1], "SELECT count(*) FROM audit_logs WHERE action = 'document.download'"
    )
    assert audit == [(1,)]


async def test_mixed_batch_reports_rejections_per_file(users: Users) -> None:
    bob = await users.register("bob@docs.test")
    pid = await _project(bob)
    first = await _upload(bob, pid, [("a.md", MARKDOWN, "text/markdown")])
    assert first.status_code == 202

    polyglot = _png() + _zip({"evil.js": b"alert(1)"})
    slip = _zip({"../../etc/passwd": b"x"})
    response = await _upload(
        bob,
        pid,
        [
            ("ok.pdf", PDF, "application/pdf"),
            ("tool.exe", b"MZ\x90\x00" + b"\x00" * 64, "application/octet-stream"),
            ("cat.png", polyglot, "image/png"),
            ("again.md", MARKDOWN, "text/markdown"),  # byte-identical to a.md
            ("src.zip", slip, "application/zip"),
            ("fake.pdf", _png(), "application/pdf"),
        ],
    )
    assert response.status_code == 202, response.text
    items = response.json()["items"]
    assert items[0]["status"] == "uploaded"
    rejected = {i["filename"]: i["error"] for i in items if i["status"] == "rejected"}
    assert rejected["tool.exe"]["code"] == "unsupported_media_type"
    assert rejected["cat.png"]["code"] == "upload_rejected"
    assert rejected["cat.png"]["context"]["reason"] == "polyglot"
    assert rejected["again.md"]["code"] == "duplicate_document"
    assert UUID(rejected["again.md"]["context"]["duplicate_of_id"])
    assert rejected["src.zip"]["context"]["reason"] == "archive_unsafe"
    assert rejected["fake.pdf"]["context"]["reason"] == "extension_mismatch"
    for error in rejected.values():
        assert error["type"] == f"urn:aifp:error:{error['code']}"
    listed = (await bob.get(f"/api/v1/projects/{pid}/documents")).json()["items"]
    assert {d["filename"] for d in listed} == {"a.md", "ok.pdf"}


async def test_permissions_and_tenancy(users: Users, db_urls: tuple[str, str]) -> None:
    owner = await users.register("own@docs.test", "Perm Co")
    viewer = await users.register("view@docs.test")
    stranger = await users.register("x@docs.test")
    await add_org_member(db_urls[1], owner.org_id, viewer.id, "viewer")
    pid = await _project(owner, visibility="organization")
    doc = (await _upload(owner, pid, [("a.md", MARKDOWN, "text/markdown")])).json()["items"][0]

    assert (await _upload(viewer, pid, [("b.md", b"# b\n", "text/markdown")])).status_code == 403
    assert (await viewer.get(f"/api/v1/projects/{pid}/documents/{doc['id']}")).status_code == 200
    assert (await viewer.delete(f"/api/v1/projects/{pid}/documents/{doc['id']}")).status_code == 403
    for url in (
        f"/api/v1/projects/{pid}/documents",
        f"/api/v1/projects/{pid}/documents/{doc['id']}",
        f"/api/v1/projects/{pid}/documents/{doc['id']}/download",
    ):
        assert (await stranger.get(url)).status_code == 404
    assert (await _upload(stranger, pid, [("c.md", b"# c\n", "text/markdown")])).status_code == 404


async def test_edit_supersede_and_delete(users: Users) -> None:
    carol = await users.register("carol@docs.test")
    pid = await _project(carol)
    items = (
        await _upload(
            carol,
            pid,
            [("v1.md", b"# v1\n", "text/markdown"), ("v2.md", b"# v2\n", "text/markdown")],
        )
    ).json()["items"]
    v1, v2 = items[0]["id"], items[1]["id"]
    patched = await carol.patch(
        f"/api/v1/projects/{pid}/documents/{v2}", json={"doc_kind": "prd", "supersedes_id": v1}
    )
    assert patched.status_code == 200
    assert (patched.json()["doc_kind"], patched.json()["supersedes_id"]) == ("prd", v1)
    assert (
        await carol.patch(f"/api/v1/projects/{pid}/documents/{v2}", json={"supersedes_id": v2})
    ).status_code == 409
    assert (
        await carol.patch(f"/api/v1/projects/{pid}/documents/{v2}", json={"doc_kind": "nonsense"})
    ).status_code == 422
    assert (await carol.delete(f"/api/v1/projects/{pid}/documents/{v1}")).status_code == 204
    assert (await carol.get(f"/api/v1/projects/{pid}/documents/{v1}")).status_code == 404
    # A deleted document no longer blocks re-uploading the same bytes.
    again = await _upload(carol, pid, [("v1.md", b"# v1\n", "text/markdown")])
    assert again.json()["items"][0]["status"] == "uploaded"


async def test_multipart_edge_cases(users: Users) -> None:
    dave = await users.register("dave@docs.test")
    pid = await _project(dave)
    url = f"/api/v1/projects/{pid}/documents"
    assert (await dave.post(url, json={"files": []})).status_code == 415
    assert (await dave.post(url, data={"doc_kind": "prd"}, files=[])).status_code in {415, 422}
    bad_hint = await _upload(dave, pid, [("a.md", b"# a\n", "text/markdown")], hints=["novel"])
    assert bad_hint.status_code == 422
    too_many = await _upload(
        dave, pid, [(f"f{i}.md", f"# {i}\n".encode(), "text/markdown") for i in range(21)]
    )
    assert too_many.status_code == 422


async def test_upload_rate_limit_per_project(db_urls: tuple[str, str]) -> None:
    app = create_app(make_settings(db_urls[0], rate_limit_uploads_per_hour=2))
    users = Users(app)
    try:
        erin = await users.register("erin@docs.test")
        pid = await _project(erin)
        response = await _upload(
            erin, pid, [(f"f{i}.md", f"# {i}\n".encode(), "text/markdown") for i in range(3)]
        )
        statuses = [i["status"] for i in response.json()["items"]]
        assert statuses == ["uploaded", "uploaded", "rejected"]
        assert response.json()["items"][2]["error"]["code"] == "rate_limited"
    finally:
        await users.close()
        await app.state.engine.dispose()


async def test_quota_is_enforced(users: Users, tmp_path: Any) -> None:
    """Quotas are configured in GiB; exercise the check directly with a tiny limit."""
    import hashlib

    from aifp.core.db import tenant_transaction
    from aifp.iam.audit import RequestMeta
    from aifp.projects import service as projects

    frank = await users.register("frank@docs.test")
    pid = UUID(await _project(frank))
    path = tmp_path / "big.md"
    path.write_bytes(b"# big\n" * 10)
    received = ReceivedFile(
        path=path,
        raw_filename="big.md",
        declared_media_type="text/markdown",
        size_bytes=path.stat().st_size,
        sha256=hashlib.sha256(path.read_bytes()).digest(),
    )
    async with (
        users.app.state.sessionmaker() as session,
        tenant_transaction(session, user_id=frank.id),
    ):
        access = await projects.load_access(session, user_id=frank.id, project_id=pid)
        outcome = await service.store_upload(
            session,
            access=access,
            user_id=frank.id,
            received=received,
            store=users.app.state.object_store,
            limits=UploadLimits(project_quota_bytes=10),
            meta=RequestMeta(),
        )
    assert outcome.document is None
    assert outcome.problem is not None
    assert outcome.problem.code.value == "quota_exceeded"

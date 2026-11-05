"""ObjectStore implementations (ADR-014, 09 SC-10). S3 runs against moto's in-process server."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from moto.server import ThreadedMotoServer
from pydantic import SecretStr

from aifp.core.objectstore import (
    LocalObjectStore,
    S3ObjectStore,
    content_disposition,
    create_object_store,
    project_key,
    validate_key,
)
from aifp.core.settings import ObjectStoreKind, Settings

ORG = UUID("01a1a600-0000-7000-8000-000000000001")
PROJECT = UUID("01a1a600-0000-7000-8000-000000000002")


def test_keys_are_scoped_to_org_and_project() -> None:
    key = project_key(ORG, PROJECT, "documents", "abc", "original")
    assert key == f"objects/{ORG}/{PROJECT}/documents/abc/original"
    for bad in [
        "objects/not-a-uuid/x/y",
        f"objects/{ORG}/{PROJECT}/../../etc/passwd",
        f"objects/{ORG}/{PROJECT}/./x",
        f"/objects/{ORG}/{PROJECT}/x",
        f"objects/{ORG}/{PROJECT}/a b",
        f"other/{ORG}/{PROJECT}/x",
    ]:
        with pytest.raises(ValueError, match="object key"):
            validate_key(bad)
    with pytest.raises(ValueError, match="object key"):
        project_key(ORG, PROJECT, "..", "secret")


def test_content_disposition_is_attachment_and_safe() -> None:
    header = content_disposition('résumé "v2".pdf')
    assert header.startswith("attachment; filename=\"r?sum? 'v2'.pdf\"")
    assert "filename*=UTF-8''r%C3%A9sum%C3%A9%20%22v2%22.pdf" in header


async def test_local_store_roundtrip(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path / "objects")
    source = tmp_path / "upload.bin"
    source.write_bytes(b"original bytes")
    key = project_key(ORG, PROJECT, "documents", "d1", "original")

    await store.check()
    assert not await store.exists(key)
    await store.put_file(key, source, content_type="application/pdf")
    assert await store.exists(key)
    local = store.local_path(key)
    assert local is not None
    assert local.read_bytes() == b"original bytes"
    assert await store.read_head(key, 8) == b"original"
    assert await store.read_head(key, 1_000) == b"original bytes"
    assert (
        await store.presigned_download_url(key, filename="a.pdf", content_type="x", ttl_s=60)
        is None
    )
    assert not list(local.parent.glob(".upload-*"))  # atomic write leaves no temp files
    await store.delete(key)
    assert not await store.exists(key)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def s3_endpoint() -> Iterator[str]:
    port = _free_port()
    server = ThreadedMotoServer(ip_address="127.0.0.1", port=port, verbose=False)
    server.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.stop()


async def test_s3_store_roundtrip_and_presigned_download(s3_endpoint: str, tmp_path: Path) -> None:
    # Built through the production factory (SigV4, path-style), as the api and worker do.
    store = create_object_store(
        Settings(
            object_store=ObjectStoreKind.S3,
            s3_endpoint=s3_endpoint,
            s3_public_endpoint=s3_endpoint.replace("127.0.0.1", "localhost"),
            s3_bucket="aifp-test",
            s3_access_key_id=SecretStr("testing"),
            s3_secret_access_key=SecretStr("testing"),
        )
    )
    assert isinstance(store, S3ObjectStore)
    await store.ensure_bucket()
    await store.ensure_bucket()  # idempotent
    await store.check()

    source = tmp_path / "spec.pdf"
    source.write_bytes(b"%PDF-1.7 test")
    key = project_key(ORG, PROJECT, "documents", "d2", "original")
    await store.put_file(key, source, content_type="application/pdf")
    assert await store.exists(key)
    assert store.local_path(key) is None
    assert await store.read_head(key, 4) == b"%PDF"  # ranged GET
    assert await store.read_head(key, 1_000) == b"%PDF-1.7 test"

    url = await store.presigned_download_url(
        key, filename="spec.pdf", content_type="application/pdf", ttl_s=300
    )
    assert url is not None
    assert url.startswith(s3_endpoint.replace("127.0.0.1", "localhost"))  # browser-facing host
    assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in url
    assert "X-Amz-Expires=300" in url
    async with httpx.AsyncClient() as http:
        response = await http.get(url)
    assert response.status_code == 200
    assert response.content == b"%PDF-1.7 test"
    assert response.headers["content-disposition"].startswith('attachment; filename="spec.pdf"')

    await store.delete(key)
    assert not await store.exists(key)
    with pytest.raises(ValueError, match="object key"):
        await store.put_file("objects/../x", source, content_type="text/plain")

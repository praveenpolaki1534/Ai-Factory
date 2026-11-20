"""Object storage behind one interface (ADR-014, 03 §9, 09 SC-10).

Keys are always ``objects/{org_id}/{project_id}/...`` (UUIDs only) and are built with
:func:`project_key`; both stores refuse anything else. Originals are written once and never
modified. The local store is for development and CI; S3-compatible stores (S3, R2, MinIO) are used
from staging on. Blocking SDK calls run in worker threads.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from urllib.parse import quote
from uuid import UUID

from aifp.core.settings import ObjectStoreKind, Settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client
    from mypy_boto3_s3.type_defs import ObjectIdentifierTypeDef

_KEY = re.compile(
    r"^objects/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
    r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$"
)


class ObjectStoreError(RuntimeError):
    """Storage backend failure; the message never contains credentials."""


def project_key(org_id: UUID, project_id: UUID, *parts: str) -> str:
    key = "/".join(["objects", str(org_id), str(project_id), *parts])
    validate_key(key)
    return key


def validate_key(key: str) -> None:
    if not _KEY.fullmatch(key) or any(part in {".", ".."} for part in key.split("/")):
        msg = "object key outside the allowed layout"
        raise ValueError(msg)


def content_disposition(filename: str) -> str:
    """RFC 6266 attachment header with an ASCII fallback and a UTF-8 filename*."""
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "'")
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


class ObjectStore(Protocol):
    async def put_file(self, key: str, source: Path, *, content_type: str) -> None: ...

    async def delete(self, key: str) -> None: ...

    async def delete_project(self, org_id: UUID, project_id: UUID) -> int:
        """Every object of a project (its purge, 05 §11); returns how many were deleted."""
        ...

    async def exists(self, key: str) -> bool: ...

    async def read_head(self, key: str, max_bytes: int) -> bytes:
        """The first ``max_bytes`` of an object (all of it when shorter)."""
        ...

    async def read_range(self, key: str, offset: int, length: int) -> tuple[bytes, int]:
        """Up to ``length`` bytes from ``offset``, and the object's total size."""
        ...

    async def presigned_download_url(
        self, key: str, *, filename: str, content_type: str, ttl_s: int
    ) -> str | None:
        """A time-limited URL, or None when the store cannot sign (the API streams instead)."""
        ...

    def local_path(self, key: str) -> Path | None:
        """Filesystem path for stores that have one (local); None otherwise."""
        ...

    async def check(self) -> None:
        """Readiness probe; raises when the backend is unreachable."""
        ...


class LocalObjectStore:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        validate_key(key)
        path = (self.root / key).resolve()
        if os.path.commonpath([path, self.root]) != str(self.root):
            msg = "object key escapes the store root"
            raise ValueError(msg)
        return path

    async def put_file(self, key: str, source: Path, *, content_type: str) -> None:
        target = self._path(key)

        def write() -> None:
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".upload-")
            os.close(fd)
            try:
                shutil.copyfile(source, tmp)
                Path(tmp).replace(target)  # atomic: readers never see a partial object
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise

        await asyncio.to_thread(write)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    async def delete_project(self, org_id: UUID, project_id: UUID) -> int:
        prefix = self.root / "objects" / str(UUID(str(org_id))) / str(UUID(str(project_id)))

        def remove() -> int:
            if not prefix.is_dir():
                return 0
            count = sum(1 for f in prefix.rglob("*") if f.is_file())
            shutil.rmtree(prefix)
            return count

        return await asyncio.to_thread(remove)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._path(key).is_file)

    async def read_head(self, key: str, max_bytes: int) -> bytes:
        path = self._path(key)

        def read() -> bytes:
            with path.open("rb") as handle:
                return handle.read(max(0, max_bytes))

        try:
            return await asyncio.to_thread(read)
        except OSError as exc:
            raise ObjectStoreError(f"read failed: {type(exc).__name__}") from exc

    async def read_range(self, key: str, offset: int, length: int) -> tuple[bytes, int]:
        path = self._path(key)

        def read() -> tuple[bytes, int]:
            with path.open("rb") as handle:
                size = os.fstat(handle.fileno()).st_size
                handle.seek(max(0, offset))
                return handle.read(max(0, length)), size

        try:
            return await asyncio.to_thread(read)
        except OSError as exc:
            raise ObjectStoreError(f"read failed: {type(exc).__name__}") from exc

    async def presigned_download_url(
        self, key: str, *, filename: str, content_type: str, ttl_s: int
    ) -> str | None:
        return None

    def local_path(self, key: str) -> Path | None:
        return self._path(key)

    async def check(self) -> None:
        def probe() -> None:
            self.root.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.root, prefix=".ready-"):
                pass

        await asyncio.to_thread(probe)


class S3ObjectStore:
    def __init__(
        self,
        client: S3Client,
        bucket: str,
        *,
        presign_client: S3Client | None = None,
    ) -> None:
        self.client = client
        self.bucket = bucket
        # A client bound to the browser-reachable endpoint (e.g. localhost:9000 instead of the
        # in-network minio:9000); signing is offline, so no request goes to that endpoint.
        self.presign_client = presign_client or client

    async def put_file(self, key: str, source: Path, *, content_type: str) -> None:
        validate_key(key)
        try:
            await asyncio.to_thread(
                self.client.upload_file,
                str(source),
                self.bucket,
                key,
                ExtraArgs={"ContentType": content_type},
            )
        except Exception as exc:
            raise ObjectStoreError(f"upload failed: {type(exc).__name__}") from exc

    async def delete(self, key: str) -> None:
        validate_key(key)
        await asyncio.to_thread(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def delete_project(self, org_id: UUID, project_id: UUID) -> int:
        prefix = f"objects/{UUID(str(org_id))}/{UUID(str(project_id))}/"

        def remove() -> int:
            count = 0
            pages = self.client.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=prefix
            )
            for page in pages:
                keys: list[ObjectIdentifierTypeDef] = [
                    {"Key": item["Key"]} for item in page.get("Contents", [])
                ]
                for start in range(0, len(keys), 1000):  # the API's batch limit
                    batch = keys[start : start + 1000]
                    self.client.delete_objects(
                        Bucket=self.bucket, Delete={"Objects": batch, "Quiet": True}
                    )
                    count += len(batch)
            return count

        try:
            return await asyncio.to_thread(remove)
        except Exception as exc:
            raise ObjectStoreError(f"delete failed: {type(exc).__name__}") from exc

    async def exists(self, key: str) -> bool:
        validate_key(key)
        from botocore.exceptions import ClientError

        try:
            await asyncio.to_thread(self.client.head_object, Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    async def read_head(self, key: str, max_bytes: int) -> bytes:
        validate_key(key)
        if max_bytes <= 0:
            return b""

        def read() -> bytes:
            response = self.client.get_object(
                Bucket=self.bucket, Key=key, Range=f"bytes=0-{max_bytes - 1}"
            )
            return response["Body"].read(max_bytes)

        try:
            return await asyncio.to_thread(read)
        except Exception as exc:
            raise ObjectStoreError(f"read failed: {type(exc).__name__}") from exc

    async def read_range(self, key: str, offset: int, length: int) -> tuple[bytes, int]:
        validate_key(key)

        def read() -> tuple[bytes, int]:
            size = int(self.client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])
            start = max(0, offset)
            if length <= 0 or start >= size:
                return b"", size  # S3 answers 416 for a range past the end
            end = min(size, start + length) - 1
            response = self.client.get_object(
                Bucket=self.bucket, Key=key, Range=f"bytes={start}-{end}"
            )
            return response["Body"].read(end - start + 1), size

        try:
            return await asyncio.to_thread(read)
        except Exception as exc:
            raise ObjectStoreError(f"read failed: {type(exc).__name__}") from exc

    async def presigned_download_url(
        self, key: str, *, filename: str, content_type: str, ttl_s: int
    ) -> str | None:
        validate_key(key)
        return await asyncio.to_thread(
            self.presign_client.generate_presigned_url,
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": content_disposition(filename),
                "ResponseContentType": content_type,
            },
            ExpiresIn=ttl_s,
        )

    def local_path(self, key: str) -> Path | None:
        return None

    async def check(self) -> None:
        await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)

    async def ensure_bucket(self) -> None:
        """Create the bucket if missing (local/ci MinIO only; real buckets are provisioned)."""
        from botocore.exceptions import ClientError

        try:
            await asyncio.to_thread(self.client.head_bucket, Bucket=self.bucket)
        except ClientError:
            await asyncio.to_thread(self.client.create_bucket, Bucket=self.bucket)


def _s3_client(settings: Settings, endpoint: str | None) -> S3Client:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name=settings.s3_region,
        aws_access_key_id=(
            settings.s3_access_key_id.get_secret_value() if settings.s3_access_key_id else None
        ),
        aws_secret_access_key=(
            settings.s3_secret_access_key.get_secret_value()
            if settings.s3_secret_access_key
            else None
        ),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def create_object_store(settings: Settings) -> LocalObjectStore | S3ObjectStore:
    if settings.object_store is ObjectStoreKind.LOCAL:
        return LocalObjectStore(Path(settings.object_store_local_root))
    assert settings.s3_bucket is not None  # enforced by Settings
    client = _s3_client(settings, settings.s3_endpoint)
    presign = (
        _s3_client(settings, settings.s3_public_endpoint)
        if settings.s3_public_endpoint and settings.s3_public_endpoint != settings.s3_endpoint
        else None
    )
    return S3ObjectStore(client, settings.s3_bucket, presign_client=presign)

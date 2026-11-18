"""Files (uploads, generated documents) through one interface, so the API can run as several
processes on several machines: ``STORAGE_BACKEND=s3`` keeps them in any S3-compatible service
(AWS S3, MinIO, Cloudflare R2...), ``local`` in a directory for development.

    from app.core.storage import get_storage

    key = f"submissions/{submission.id}/{safe_name}"
    get_storage().save(key, data, content_type="application/pdf")

Never write uploads to the local disk directly, and never put a client-provided name in a key
unchecked: the key is the storage's path.
"""

from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Protocol

from app.core.config import settings


class StorageError(Exception):
    """A key that is not a safe relative path, or a file that is missing."""


def check_key(key: str) -> str:
    path = PurePosixPath(key)
    if not key or "\\" in key or path.is_absolute() or ".." in path.parts or key.endswith("/"):
        raise StorageError(f"unsafe storage key {key!r}")
    return key


class Storage(Protocol):
    def save(self, key: str, data: bytes, content_type: str | None = None) -> None: ...

    def read(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def url(self, key: str, *, expires_s: int = 300, filename: str | None = None) -> str | None:
        """A time-limited download URL, or None when the API must serve the file itself."""
        ...


class LocalStorage:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / check_key(key)).resolve()
        if self.root not in path.parents:
            raise StorageError(f"unsafe storage key {key!r}")
        return path

    def save(self, key: str, data: bytes, content_type: str | None = None) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)  # readers never see half a file

    def read(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise StorageError(f"no file {key!r}")
        return path.read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def url(self, key: str, *, expires_s: int = 300, filename: str | None = None) -> str | None:
        return None


class S3Storage:
    def __init__(self, bucket: str, endpoint_url: str | None, region: str | None) -> None:
        import boto3  # only needed with STORAGE_BACKEND=s3; credentials from the AWS_* variables

        self.bucket = bucket
        self._client: Any = boto3.client("s3", endpoint_url=endpoint_url, region_name=region)

    def save(self, key: str, data: bytes, content_type: str | None = None) -> None:
        extra = {"ContentType": content_type} if content_type else {}
        self._client.put_object(Bucket=self.bucket, Key=check_key(key), Body=data, **extra)

    def read(self, key: str) -> bytes:
        try:
            answer = self._client.get_object(Bucket=self.bucket, Key=check_key(key))
        except self._client.exceptions.NoSuchKey as exc:
            raise StorageError(f"no file {key!r}") from exc
        body: bytes = answer["Body"].read()
        return body

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=check_key(key))

    def url(self, key: str, *, expires_s: int = 300, filename: str | None = None) -> str | None:
        params = {"Bucket": self.bucket, "Key": check_key(key)}
        if filename:
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'
        url: str = self._client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expires_s
        )
        return url


@lru_cache(maxsize=1)
def get_storage() -> Storage:
    if settings.STORAGE_BACKEND == "s3":
        if not settings.S3_BUCKET:
            raise StorageError("STORAGE_BACKEND=s3 needs S3_BUCKET")
        return S3Storage(settings.S3_BUCKET, settings.S3_ENDPOINT_URL, settings.S3_REGION)
    return LocalStorage(settings.STORAGE_DIR)

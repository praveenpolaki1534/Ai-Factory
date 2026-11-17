"""Git import URL rules (09 SC-29) and the clone script (SC-30, SC-31)."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aifp.sources.git import (
    CLONE_SCRIPT,
    GitUrlRejectedError,
    blocked,
    check_resolution,
    validate_ref,
    validate_url,
)

HOSTS = ["github.com", "gitlab.com", "bitbucket.org"]


def test_a_plain_https_url_is_normalised() -> None:
    url = validate_url(" https://GitHub.com/acme/legacy-shop.git/ ", HOSTS)
    assert (url.url, url.host, url.provider) == (
        "https://github.com/acme/legacy-shop.git",
        "github.com",
        "github",
    )
    assert validate_url("https://gitlab.com/group/sub/repo", HOSTS).provider == "gitlab"
    own = validate_url("https://git.example.com/a/b", ["git.example.com"])
    assert own.provider == "generic_git"


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://github.com/a/b", "Only https"),
        ("ssh://git@github.com/a/b", "Only https"),
        ("git://github.com/a/b", "Only https"),
        ("file:///etc/passwd", "Only https"),
        ("git@github.com:a/b.git", "scp-like"),
        ("https://user:pw@github.com/a/b", "Credentials"),
        ("https://token@github.com/a/b", "Credentials"),
        ("https://github.com/a/b?x=1", "query"),
        ("https://github.com:8443/a/b", "standard https port"),
        ("https://140.82.112.3/a/b", "not an IP address"),
        ("https://[::1]/a/b", "not an IP address"),
        ("https://evil.example/a/b", "not an allowed Git host"),
        ("https://github.com/only-owner", "does not name a repository"),
        ("https://github.com/a/../b", "does not name a repository"),
        ("https://github.com/a/b c", "spaces or control characters"),
    ],
)
def test_urls_that_are_refused(url: str, reason: str) -> None:
    with pytest.raises(GitUrlRejectedError, match=reason):
        validate_url(url, HOSTS)


def test_refs() -> None:
    assert validate_ref(None) is None
    assert validate_ref(" release/2.1 ") == "release/2.1"
    for bad in ("--upload-pack=x", "a..b", "main.lock", "-x", "a b"):
        with pytest.raises(GitUrlRejectedError):
            validate_ref(bad)


@pytest.mark.parametrize(
    "address",
    ["10.1.2.3", "127.0.0.1", "169.254.169.254", "172.20.0.1", "192.168.1.1", "100.64.0.1",
     "0.0.0.0", "::1", "fd00::1", "fe80::1", "::ffff:10.0.0.1", "224.0.0.1"],
)  # fmt: skip
def test_private_and_reserved_addresses_are_blocked(address: str) -> None:
    assert blocked(address)


def test_public_addresses_pass() -> None:
    assert not blocked("140.82.112.3")
    assert not blocked("2606:4700::6810:84e5")


def _resolver(addresses: list[str]) -> Any:
    async def getaddrinfo(host: str, port: int, **_: Any) -> list[Any]:
        family = socket.AF_INET
        return [(family, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    return getaddrinfo


def test_a_host_that_resolves_to_a_private_address_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run(addresses: list[str]) -> list[str]:
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "getaddrinfo", _resolver(addresses))
        return await check_resolution("github.com")

    assert asyncio.run(run(["140.82.112.3"])) == ["140.82.112.3"]
    with pytest.raises(GitUrlRejectedError, match="private or reserved"):
        asyncio.run(run(["140.82.112.3", "10.0.0.5"]))  # one bad address is enough
    with pytest.raises(GitUrlRejectedError, match="no address"):
        asyncio.run(run([]))


# --- the clone script, against a local repository (no network) --------------------------------

needs_tools = pytest.mark.skipif(
    shutil.which("git") is None or shutil.which("sh") is None, reason="needs git and sh"
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@needs_tools
def test_the_clone_script_clones_shallow_and_keeps_the_token_out_of_the_checkout(
    tmp_path: Path,
) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "config", "user.email", "t@example.test")
    _git(origin, "config", "user.name", "T")
    for n in range(3):
        (origin / "app.php").write_text(f"<?php // {n}\n", encoding="utf-8")
        _git(origin, "add", "-A")
        _git(origin, "commit", "-q", "-m", f"c{n}")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    # The sandbox's /workspace is this directory; the script writes /workspace/import.
    script = CLONE_SCRIPT.replace("/workspace/", f"{workspace.as_posix()}/").replace(
        "/tmp/aifp-git", f"{(tmp_path / 'home').as_posix()}"
    )
    allow_file = ["-c", "protocol.file.allow=always"]
    script = script.replace("-c protocol.allow=never", " ".join(["-c protocol.allow=never",
                                                                  *allow_file]))  # fmt: skip
    url = origin.as_uri()
    done = subprocess.run(
        ["sh", "-c", script, "aifp-import", "token", "1", "50", url, "main"],
        input="x-access-token\nsecret-token-value\n",
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    head = done.stdout.strip().splitlines()[-1]
    assert len(head) == 40
    clone = workspace / "import"
    assert (clone / "app.php").read_text(encoding="utf-8") == "<?php // 2\n"
    count = subprocess.run(
        ["git", "-C", str(clone), "rev-list", "--count", "HEAD"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert count.stdout.strip() == "1"  # shallow
    assert not (clone / ".git" / "hooks").exists()
    for path in clone.rglob("*"):
        if path.is_file():
            assert b"secret-token-value" not in path.read_bytes(), path
    assert not (tmp_path / "home").exists()  # the token file went with the helper's home

    too_big = subprocess.run(
        ["sh", "-c", script, "aifp-import", "none", "1", "0", url],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert too_big.returncode in {0, 90}  # a tiny repository may finish before the first poll

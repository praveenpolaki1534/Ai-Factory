"""Git import: which URLs are accepted (09 SC-29) and how the clone runs (SC-30, SC-31).

**URL validation**, in the api (syntax and host) and again in the worker (DNS) before anything
touches the network:

1. Strict parse; the scheme is ``https``; no credentials in the URL (they travel separately);
   no query, fragment, port other than 443, or control characters.
2. The host is a DNS name (IP literals are refused) on ``AIFP_GIT_ALLOWED_HOSTS``.
3. Every A/AAAA address of the host is public: any private, loopback, link-local (including the
   cloud metadata address), carrier-grade NAT, benchmark, multicast or reserved address rejects
   the URL. The egress proxy refuses private destinations again at connect time, which defeats
   DNS rebinding (SC-32).

**The clone** (:data:`CLONE_SCRIPT`) runs in a one-off ``import`` sandbox whose only way out is
the proxy's git port. Git runs without system config, hooks, redirects, submodules or LFS,
shallow (``AIFP_GIT_CLONE_DEPTH``), under a wall-clock limit, and is killed when the checkout
grows past ``AIFP_GIT_MAX_REPO_MB``. Values reach the script as positional arguments, never by
text substitution. A token comes on stdin, is written to a file in the sandbox's tmpfs read by
a one-shot ``GIT_ASKPASS`` helper, and is deleted after the clone: it is never in argv, the
environment, a log or ``.git/config``.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

PROVIDERS = {"github.com": "github", "gitlab.com": "gitlab", "bitbucket.org": "bitbucket"}
DEFAULT_HOSTS = list(PROVIDERS)
_HOST = re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"
)
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_BLOCKED = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
        "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15", "224.0.0.0/4",
        "240.0.0.0/4", "::/128", "::1/128", "fc00::/7", "fe80::/10", "ff00::/8",
    )
]  # fmt: skip


class GitUrlRejectedError(ValueError):
    """The URL is not one the platform clones; the message says why (shown to the tenant)."""


@dataclass(frozen=True, slots=True)
class GitUrl:
    url: str  # normalised: https://host/path, no trailing slash
    host: str
    provider: str  # github | gitlab | bitbucket | generic_git


def validate_url(raw: str, allowed_hosts: list[str]) -> GitUrl:
    """SC-29 steps 1 and 2: the URL's shape and its host."""
    text = raw.strip()
    if any(ord(ch) < 0x21 or ord(ch) == 0x7F for ch in text):
        raise GitUrlRejectedError("The URL contains spaces or control characters")
    if re.match(r"^[\w.-]+@[\w.-]+:", text):
        raise GitUrlRejectedError("Only https URLs are accepted (not the scp-like SSH form)")
    parts = urlsplit(text)
    if parts.scheme.lower() != "https":
        raise GitUrlRejectedError("Only https repository URLs are accepted")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise GitUrlRejectedError(
            "Credentials do not belong in the URL; give a token separately instead"
        )
    if parts.query or parts.fragment:
        raise GitUrlRejectedError("The URL has a query or a fragment")
    try:
        port = parts.port
    except ValueError as exc:
        raise GitUrlRejectedError("The URL's port is not a number") from exc
    if port not in (None, 443):
        raise GitUrlRejectedError("Only the standard https port is accepted")
    host = (parts.hostname or "").lower().rstrip(".")
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    else:
        raise GitUrlRejectedError("The host must be a name, not an IP address")
    if not _HOST.match(host):
        raise GitUrlRejectedError("The host is not a valid domain name")
    allowed = {h.strip().lower().rstrip(".") for h in allowed_hosts if h.strip()}
    if allowed and host not in allowed:
        raise GitUrlRejectedError(
            f"{host} is not an allowed Git host ({', '.join(sorted(allowed))})"
        )
    path = parts.path.rstrip("/")
    segments = [s for s in path.split("/") if s]
    if len(segments) < 2 or any(s in {".", ".."} for s in segments):
        raise GitUrlRejectedError("The URL does not name a repository (https://host/owner/repo)")
    return GitUrl(f"https://{host}/{'/'.join(segments)}", host, PROVIDERS.get(host, "generic_git"))


def validate_ref(ref: str | None) -> str | None:
    """A branch or tag name for ``--branch`` (no leading dash, no ``..``)."""
    if ref is None or not ref.strip():
        return None
    value = ref.strip()
    if not _REF.match(value) or ".." in value or value.endswith((".lock", "/")):
        raise GitUrlRejectedError("The branch or tag name is not valid")
    return value


def blocked(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in network for network in _BLOCKED if network.version == ip.version)


async def check_resolution(host: str) -> list[str]:
    """SC-29 step 3: the host's addresses, all public; raises when any is not or none exist."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise GitUrlRejectedError(f"{host} could not be resolved") from exc
    addresses = sorted({str(info[4][0]) for info in infos})
    if not addresses:
        raise GitUrlRejectedError(f"{host} has no address")
    if any(blocked(a) for a in addresses):
        raise GitUrlRejectedError(f"{host} resolves to a private or reserved address")
    return addresses


# Runs as: sh -c CLONE_SCRIPT aifp-import <mode: token|none> <depth> <max_mb> <url> [ref].
# A token comes on stdin as two lines: user, token. Exit 90: over the size limit.
CLONE_SCRIPT = r"""
mode="$1"; depth="$2"; max_mb="$3"; url="$4"; ref="${5:-}"
export HOME=/tmp/aifp-git GIT_TERMINAL_PROMPT=0 GIT_LFS_SKIP_SMUDGE=1 GIT_CONFIG_NOSYSTEM=1
umask 077
rm -rf "$HOME" /workspace/import
mkdir -p "$HOME"
if [ "$mode" = token ]; then
  IFS= read -r user || true
  IFS= read -r secret || true
  printf '%s' "$user" > "$HOME/.user"
  printf '%s' "$secret" > "$HOME/.token"
  secret=
  printf '#!/bin/sh\ncase "$1" in Username*) cat "$HOME/.user";; *) cat "$HOME/.token";; esac\n' \
    > "$HOME/askpass"
  chmod 700 "$HOME/askpass"
  export GIT_ASKPASS="$HOME/askpass"
fi
if [ -n "$ref" ]; then set -- --branch "$ref"; else set --; fi
git -c protocol.allow=never -c protocol.https.allow=always -c http.followRedirects=false \
    -c core.hooksPath=/dev/null -c submodule.recurse=false -c fetch.recurseSubmodules=false \
    -c core.fsmonitor=false -c credential.helper= \
    clone --quiet --no-recurse-submodules --no-tags --depth "$depth" --single-branch "$@" \
    -- "$url" /workspace/import &
pid=$!
over=0
while kill -0 "$pid" 2>/dev/null; do
  size=$(du -sm /workspace/import 2>/dev/null | cut -f1)
  if [ "${size:-0}" -gt "$max_mb" ]; then over=1; kill "$pid" 2>/dev/null; break; fi
  sleep 2
done
wait "$pid"; code=$?
rm -rf "$HOME"
if [ "$over" = 1 ]; then echo "the repository is larger than $max_mb MB" >&2; exit 90; fi
if [ "$code" != 0 ]; then exit "$code"; fi
rm -rf /workspace/import/.git/hooks
git -C /workspace/import rev-parse HEAD
"""

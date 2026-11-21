"""The branches of a repository to import, for the import form's branch picker (17 §4, E6).

A Git URL is already checked (:func:`aifp.sources.git.validate_url`: https, an allowed host).
For GitHub, GitLab and Bitbucket, the host's REST API lists the branches and names the default
one, with the person's token when the repository is private. The token is used for this call
only, in a header, and never stored or logged. Calls go through the outbound rules
(:mod:`aifp.core.provider_http`) to the providers' fixed API hosts; nothing is cloned. Other
hosts have no such API, and the person types the branch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from aifp.core.netguard import Resolver, system_resolver
from aifp.core.provider_http import Http, ProviderError
from aifp.sources.git import GitUrl

MAX_BRANCHES = 100
API = {
    "github": "https://api.github.com",
    "gitlab": "https://gitlab.com/api/v4",
    "bitbucket": "https://api.bitbucket.org/2.0",
}


class BranchesUnavailableError(Exception):
    """The branches could not be listed; the message says why and is safe to show."""


@dataclass(frozen=True, slots=True)
class Branches:
    default: str | None
    names: list[str]
    truncated: bool


def _owner_and_name(repo: GitUrl) -> list[str]:
    path = repo.url.split(repo.host, 1)[1].strip("/").removesuffix(".git")
    parts = [p for p in path.split("/") if p]
    if len(parts) < 2 or (repo.provider != "gitlab" and len(parts) != 2):
        raise BranchesUnavailableError("The URL does not name a repository (owner/name)")
    return parts


def _names(items: Any, key: str = "name") -> list[str]:
    return [str(i[key]) for i in items or [] if isinstance(i, dict) and i.get(key)]


async def list_branches(
    repo: GitUrl,
    token: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
) -> Branches:
    if repo.provider not in API:
        raise BranchesUnavailableError(
            "Branches can be listed for GitHub, GitLab and Bitbucket; type the branch for this host"
        )
    parts = _owner_and_name(repo)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    http = Http(API[repo.provider], headers, transport=transport, resolver=resolver)
    try:
        if repo.provider == "github":
            base = f"repos/{quote(parts[0], safe='')}/{quote(parts[1], safe='')}"
            info = await http.call("GET", base) or {}
            default = info.get("default_branch")
            names = _names(
                await http.call("GET", f"{base}/branches", params={"per_page": MAX_BRANCHES})
            )
        elif repo.provider == "gitlab":
            base = f"projects/{quote('/'.join(parts), safe='')}"
            info = await http.call("GET", base) or {}
            default = info.get("default_branch")
            names = _names(
                await http.call(
                    "GET", f"{base}/repository/branches", params={"per_page": MAX_BRANCHES}
                )
            )
        else:
            base = f"repositories/{quote(parts[0], safe='')}/{quote(parts[1], safe='')}"
            info = await http.call("GET", base) or {}
            default = (info.get("mainbranch") or {}).get("name")
            page = await http.call("GET", f"{base}/refs/branches", params={"pagelen": MAX_BRANCHES})
            names = _names((page or {}).get("values"))
    except ProviderError as exc:
        if exc.status == 404:
            raise BranchesUnavailableError(
                "The repository was not found, or it is private: give a token that can read it"
            ) from None
        if exc.status in {401, 403}:
            raise BranchesUnavailableError(
                "The host refused the token, or it cannot read this repository"
            ) from None
        raise BranchesUnavailableError(f"The branches could not be listed: {exc.message}") from None
    default_name = str(default) if default else None
    ordered = sorted(dict.fromkeys(names), key=lambda n: (n != default_name, n.lower()))
    return Branches(default_name, ordered[:MAX_BRANCHES], len(names) >= MAX_BRANCHES)

"""Listing a repository's branches for the import form (17 §4, E6): GitHub, GitLab and Bitbucket
answer through their REST APIs (a mock transport here, no network), the default branch first;
other hosts and failures say what to do, never echoing the token."""

from __future__ import annotations

import httpx
import pytest

from aifp.sources import branches, git

TOKEN = "github_pat_" + "z" * 40  # the shape of a token, not a real one


def answering(routes: dict[str, object], seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert TOKEN not in str(request.url)
        answer = routes.get(request.url.raw_path.decode().split("?")[0])  # as sent: %2F kept
        if answer is None:
            return httpx.Response(404, json={"message": "Not Found"})
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    return httpx.MockTransport(handler)


def repo(url: str) -> git.GitUrl:
    return git.validate_url(url, git.DEFAULT_HOSTS)


async def test_github_lists_the_default_branch_first() -> None:
    seen: list[httpx.Request] = []
    transport = answering(
        {
            "/repos/acme/hrms": {"default_branch": "develop"},
            "/repos/acme/hrms/branches": [{"name": "main"}, {"name": "develop"},
                                          {"name": "feature/leave"}],
        },
        seen,
    )  # fmt: skip
    found = await branches.list_branches(
        repo("https://github.com/acme/hrms.git"), TOKEN, transport=transport
    )
    assert found == branches.Branches("develop", ["develop", "feature/leave", "main"], False)
    assert {r.headers["Authorization"] for r in seen} == {f"Bearer {TOKEN}"}
    assert seen[1].url.params["per_page"] == "100"


async def test_gitlab_and_bitbucket() -> None:
    seen: list[httpx.Request] = []
    gitlab = answering(
        {
            "/api/v4/projects/acme%2Fplatform%2Fhrms": {"default_branch": "main"},
            "/api/v4/projects/acme%2Fplatform%2Fhrms/repository/branches": [{"name": "main"}],
        },
        seen,
    )
    found = await branches.list_branches(
        repo("https://gitlab.com/acme/platform/hrms"), None, transport=gitlab
    )
    assert (found.default, found.names) == ("main", ["main"])
    assert "Authorization" not in seen[0].headers  # a public repository needs no token
    bitbucket = answering(
        {
            "/2.0/repositories/acme/hrms": {"mainbranch": {"name": "master"}},
            "/2.0/repositories/acme/hrms/refs/branches": {"values": [{"name": "master"},
                                                                     {"name": "release"}]},
        },
        seen,
    )  # fmt: skip
    found = await branches.list_branches(
        repo("https://bitbucket.org/acme/hrms.git"), None, transport=bitbucket
    )
    assert (found.default, found.names) == ("master", ["master", "release"])


async def test_what_cannot_be_listed_says_what_to_do() -> None:
    seen: list[httpx.Request] = []
    private = answering({}, seen)
    with pytest.raises(branches.BranchesUnavailableError, match="give a token that can read it"):
        await branches.list_branches(
            repo("https://github.com/acme/secret"), None, transport=private
        )
    refused = answering({"/repos/acme/hrms": httpx.Response(401, text=TOKEN)}, seen)
    with pytest.raises(branches.BranchesUnavailableError) as raised:
        await branches.list_branches(repo("https://github.com/acme/hrms"), TOKEN, transport=refused)
    assert "refused the token" in str(raised.value)
    assert TOKEN not in str(raised.value)
    other = git.validate_url("https://git.example.com/acme/hrms", ["git.example.com"])
    with pytest.raises(branches.BranchesUnavailableError, match="type the branch for this host"):
        await branches.list_branches(other, None)
    with pytest.raises(branches.BranchesUnavailableError, match="does not name a repository"):
        await branches.list_branches(
            git.GitUrl("https://github.com/acme/hrms/tree", "github.com", "github"),
            None,
            transport=private,
        )


async def test_long_lists_are_cut_and_said_to_be() -> None:
    seen: list[httpx.Request] = []
    many = [{"name": f"b{i:03d}"} for i in range(100)]
    transport = answering(
        {"/repos/acme/big": {"default_branch": "b050"}, "/repos/acme/big/branches": many}, seen
    )
    found = await branches.list_branches(
        repo("https://github.com/acme/big"), None, transport=transport
    )
    assert found.truncated
    assert found.names[0] == "b050"
    assert len(found.names) == 100

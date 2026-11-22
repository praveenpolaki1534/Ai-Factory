"""Project-management providers (17 §6, E5): each client against a stand-in provider (an httpx
mock transport, no network). What it sends (method, path, the token only in a header), what it
reads back (accounts, resources, states, items with their acceptance criteria), and how failures
and outbound rules surface. Also the text helpers and the default state mapping."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from aifp.core.provider_http import Http, ProviderError
from aifp.integrations import providers
from aifp.integrations.providers import Credential, ItemRef, State
from aifp.integrations.text import adf_text, criteria, html_text

TOKEN = "tok_" + "x" * 30  # the shape of a token, not a real one


class Provider:
    """Routes ``(METHOD, path)`` (or ``POST graphql`` by the query's first word after the
    operation keyword) to answers, and records every request."""

    def __init__(self, routes: dict[tuple[str, str], Any]) -> None:
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert TOKEN not in str(request.url), "the token must never be in a URL"
        key = (request.method, request.url.path)
        if key not in self.routes and request.method == "POST" and request.content:
            body = json.loads(request.content)
            if isinstance(body, dict) and "query" in body:
                words = body["query"].replace("{", " ").replace("(", " ").split()
                key = ("GQL", words[1] if words[0] in {"query", "mutation"} else words[0])
        answer = self.routes.get(key)
        if answer is None:
            return httpx.Response(404, json={"error": f"no route {key}"})
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    def client(self, credential: Credential) -> providers.Client:
        return providers.client_for(credential, transport=httpx.MockTransport(self.handler))

    def bodies(self) -> list[Any]:
        return [json.loads(r.content) if r.content else None for r in self.requests]


def basic(user: str, secret: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode()


# --- text ------------------------------------------------------------------------------------


def item(value: str) -> dict[str, Any]:
    paragraph = {"type": "paragraph", "content": [{"type": "text", "text": value}]}
    return {"type": "listItem", "content": [paragraph]}


def test_jira_documents_become_text_with_their_criteria() -> None:
    doc = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Managers rate reviews."}]},
            {"type": "heading", "attrs": {"level": 3},
             "content": [{"type": "text", "text": "Acceptance criteria"}]},
            {"type": "bulletList", "content": [item("Ratings go from 1 to 5"),
                                               item("A rating is required")]},
            {"type": "heading", "attrs": {"level": 3},
             "content": [{"type": "text", "text": "Notes"}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "- not a criterion"}]},
        ],
    }  # fmt: skip
    text = adf_text(doc)
    assert text.splitlines()[:2] == ["Managers rate reviews.", "### Acceptance criteria"]
    assert criteria(text) == ["Ratings go from 1 to 5", "A rating is required"]


def test_criteria_in_the_forms_people_write_them() -> None:
    assert criteria("Intro\n\n**Acceptance Criteria:**\n- [ ] one\n- [x] two\n\nOther:\n- x") == [
        "one",
        "two",
    ]
    gherkin = "## Acceptance criteria\nGiven a manager\nWhen they rate 6\nThen it is refused"
    assert criteria(gherkin) == ["Given a manager", "When they rate 6", "Then it is refused"]
    assert criteria("1. numbered\n2. list") == []  # no heading, no criteria
    assert criteria("Acceptance criteria\n1) first\n2) second, which\n   wraps") == [
        "first",
        "second, which wraps",
    ]


def test_azure_devops_html_becomes_text() -> None:
    value = "<div>Rate <b>reviews</b>&nbsp;now</div><ul><li>One</li><li>Two &amp; three</li></ul>"
    assert html_text(value) == "Rate reviews now\n\n- One\n- Two & three"
    assert html_text("<script>alert(1)</script>Safe") == "Safe"


def test_base_urls() -> None:
    assert providers.normalize_base_url("jira", "https://acme.atlassian.net/jira/") == (
        "https://acme.atlassian.net"
    )
    assert providers.normalize_base_url("azure_devops", "https://dev.azure.com/acme/hr/") == (
        "https://dev.azure.com/acme"
    )
    assert providers.normalize_base_url("linear", None) == "https://api.linear.app/graphql"
    for provider, bad in (("jira", "http://acme.atlassian.net"), ("jira", None),
                          ("azure_devops", "https://dev.azure.com/"),
                          ("jira", "https://u:p@acme.atlassian.net")):  # fmt: skip
        with pytest.raises(ValueError, match=r"Give the|Credentials"):
            providers.normalize_base_url(provider, bad)


def test_the_default_state_mapping() -> None:
    states = [
        State("1", "Backlog", "todo"),
        State("2", "In Progress", "in_progress"),
        State("3", "Code Review", None),
        State("4", "Done", "done"),
    ]
    assert providers.default_status_map(states) == {
        "planned": "1",
        "in_progress": "2",
        "in_review": "3",
        "done": "4",
    }
    assert providers.default_status_map([State("9", "Doing")])["in_review"] is None


# --- Jira Cloud ------------------------------------------------------------------------------

JIRA = Credential("jira", "https://acme.atlassian.net", "me@acme.test", TOKEN)


async def test_jira() -> None:
    issue = {
        "id": "10001",
        "key": "HR-7",
        "fields": {
            "summary": "Performance reviews",
            "description": {"type": "doc", "content": [
                {"type": "paragraph", "content": [{"type": "text",
                                                    "text": "Acceptance criteria:"}]},
                {"type": "bulletList", "content": [{"type": "listItem", "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": "Rated 1-5"}]}]}]},
            ]},
            "issuetype": {"name": "Story"},
            "status": {"name": "To Do"},
            "parent": {"id": "10000"},
            "updated": "2026-11-20T10:00:00.000+0000",
        },
    }  # fmt: skip
    pages = iter([
        {"issues": [issue], "nextPageToken": "p2", "isLast": False},
        {"issues": [{**issue, "id": "10002", "key": "HR-8"}], "isLast": True},
    ])  # fmt: skip
    site = Provider({
        ("GET", "/rest/api/3/myself"): {"accountId": "a1", "displayName": "Mia"},
        ("GET", "/rest/api/3/project/search"): {"values": [{"id": "100", "key": "HR",
                                                            "name": "HRMS"}], "isLast": True},
        ("GET", "/rest/api/3/project/100/statuses"): [
            {"name": "Story", "statuses": [
                {"id": "1", "name": "To Do", "statusCategory": {"key": "new"}},
                {"id": "3", "name": "In Progress", "statusCategory": {"key": "indeterminate"}},
                {"id": "5", "name": "In Review", "statusCategory": {"key": "indeterminate"}},
                {"id": "4", "name": "Done", "statusCategory": {"key": "done"}}]},
            {"name": "Bug", "statuses": [{"id": "1", "name": "To Do",
                                          "statusCategory": {"key": "new"}}]},
        ],
        ("POST", "/rest/api/3/search/jql"): lambda _: next(pages),
        ("GET", "/rest/api/3/issue/HR-7/transitions"): {"transitions": [
            {"id": "21", "to": {"id": "3", "name": "In Progress"}},
            {"id": "31", "to": {"id": "5", "name": "In Review"}}]},
        ("POST", "/rest/api/3/issue/HR-7/transitions"): httpx.Response(204),
        ("POST", "/rest/api/3/issue/HR-7/comment"): {"id": "c1"},
    })  # fmt: skip
    client = site.client(JIRA)
    assert await client.account() == providers.Account("a1", "Mia")
    assert await client.resources() == [providers.Resource("100", "HRMS", "HR")]
    states = await client.states("100")
    assert [(s.id, s.category) for s in states] == [
        ("1", "todo"), ("3", "in_progress"), ("5", "in_review"), ("4", "done")
    ]  # fmt: skip
    items = await client.items("100")
    assert [i.key for i in items] == ["HR-7", "HR-8"]
    first = items[0]
    assert (first.item_type, first.status, first.parent_external_id) == ("story", "To Do", "10000")
    assert first.url == "https://acme.atlassian.net/browse/HR-7"
    assert first.criteria == ["Rated 1-5"]
    assert site.bodies()[-1]["nextPageToken"] == "p2"
    assert site.bodies()[-2]["jql"] == "project = 100 ORDER BY updated DESC"
    await client.transition("100", ItemRef("10001", "HR-7"), states[2])
    assert site.bodies()[-1] == {"transition": {"id": "31"}}
    await client.comment("100", ItemRef("10001", "HR-7"), "Built:", "https://aif.test/r/1")
    adf = site.bodies()[-1]["body"]["content"][0]["content"]
    assert adf[1]["marks"][0]["attrs"]["href"] == "https://aif.test/r/1"
    assert {r.headers["Authorization"] for r in site.requests} == {basic("me@acme.test", TOKEN)}
    with pytest.raises(ProviderError, match="no transition of HR-7 leads to Done"):
        await client.transition("100", ItemRef("10001", "HR-7"), states[3])
    with pytest.raises(ProviderError, match="not a valid identifier"):
        await client.items("100 OR project = SECRET")


# --- Azure DevOps ----------------------------------------------------------------------------

ADO = Credential("azure_devops", "https://dev.azure.com/acme", None, TOKEN)


async def test_azure_devops() -> None:
    org = Provider({
        ("GET", "/acme/_apis/connectionData"): {"authenticatedUser": {
            "id": "u1", "providerDisplayName": "Mia"}},
        ("GET", "/acme/_apis/projects"): {"value": [{"id": "p-guid", "name": "HRMS"}]},
        ("GET", "/acme/p-guid/_apis/wit/workitemtypes"): {"value": [
            {"name": "User Story", "states": [{"name": "New", "category": "Proposed"},
                                             {"name": "Active", "category": "InProgress"},
                                             {"name": "Resolved", "category": "Resolved"},
                                             {"name": "Closed", "category": "Completed"},
                                             {"name": "Removed", "category": "Removed"}]},
            {"name": "Test Case", "states": [{"name": "Design", "category": "Proposed"}]}]},
        ("POST", "/acme/p-guid/_apis/wit/wiql"): {"workItems": [{"id": 42}, {"id": 43}]},
        ("POST", "/acme/p-guid/_apis/wit/workitemsbatch"): {"value": [
            {"id": 42, "rev": 7, "fields": {
                "System.Title": "Leave balances", "System.WorkItemType": "User Story",
                "System.State": "New", "System.Parent": 40,
                "System.Description": "<div>Show balances.</div>",
                "Microsoft.VSTS.Common.AcceptanceCriteria":
                    "<ul><li>Balance per type</li><li>Updated nightly</li></ul>"}},
            {"id": 43, "rev": 2, "fields": {"System.Title": "Fix login", "System.WorkItemType":
                                            "Bug", "System.State": "Active"}}]},
        ("PATCH", "/acme/_apis/wit/workitems/42"): {"id": 42},
        ("POST", "/acme/p-guid/_apis/wit/workItems/42/comments"): {"id": 1},
    })  # fmt: skip
    client = org.client(ADO)
    assert (await client.account()).name == "Mia"
    assert await client.resources() == [providers.Resource("p-guid", "HRMS")]
    states = await client.states("p-guid")
    assert [(s.id, s.category) for s in states] == [
        ("New", "todo"), ("Active", "in_progress"), ("Resolved", "in_review"), ("Closed", "done")
    ]  # fmt: skip
    items = await client.items("p-guid")
    assert [(i.key, i.item_type, i.revision) for i in items] == [
        ("#42", "story", "7"), ("#43", "bug", "2")
    ]  # fmt: skip
    assert items[0].criteria == ["Balance per type", "Updated nightly"]
    assert items[0].url == "https://dev.azure.com/acme/_workitems/edit/42"
    assert items[0].parent_external_id == "40"
    wiql = org.bodies()[3]["query"]
    assert "[System.TeamProject] = @project" in wiql
    assert "'Test Case'" in wiql
    await client.transition("p-guid", ItemRef("42", "#42"), states[2])
    patch = org.requests[-1]
    assert patch.headers["Content-Type"] == "application/json-patch+json"
    assert json.loads(patch.content) == [
        {"op": "add", "path": "/fields/System.State", "value": "Resolved"}
    ]
    await client.comment("p-guid", ItemRef("42", "#42"), "Done <now>", "https://aif.test/r?a=1&b")
    assert org.bodies()[-1]["text"] == (
        'Done &lt;now&gt; <a href="https://aif.test/r?a=1&amp;b">https://aif.test/r?a=1&amp;b</a>'
    )
    assert {r.headers["Authorization"] for r in org.requests} == {basic("", TOKEN)}


# --- Linear ----------------------------------------------------------------------------------

LINEAR = Credential("linear", None, None, TOKEN)


async def test_linear() -> None:
    issue = {"id": "i1", "identifier": "ENG-12", "title": "Export to CSV",
             "description": "## Acceptance criteria\n- Every column\n- UTF-8",
             "url": "https://linear.app/acme/issue/ENG-12", "updatedAt": "2026-11-20",
             "state": {"id": "s1", "name": "Todo"}, "parent": None}  # fmt: skip
    api = Provider({
        ("GQL", "viewer"): {"data": {"viewer": {"id": "v1", "name": "Mia"}}},
        ("GQL", "teams"): {"data": {"teams": {"nodes": [{"id": "t1", "key": "ENG",
                                                         "name": "Engineering"}]}}},
        ("GQL", "States"): {"data": {"team": {"states": {"nodes": [
            {"id": "s1", "name": "Todo", "type": "unstarted"},
            {"id": "s2", "name": "In Progress", "type": "started"},
            {"id": "s3", "name": "In Review", "type": "started"},
            {"id": "s4", "name": "Done", "type": "completed"}]}}}},
        ("GQL", "Issues"): {"data": {"issues": {"nodes": [issue],
                                                 "pageInfo": {"hasNextPage": False}}}},
        ("GQL", "Move"): {"data": {"issueUpdate": {"success": True}}},
        ("GQL", "Comment"): {"data": {"commentCreate": {"success": False}}},
    })  # fmt: skip
    client = api.client(LINEAR)
    assert (await client.account()).name == "Mia"
    assert await client.resources() == [providers.Resource("t1", "Engineering", "ENG", "team")]
    states = await client.states("t1")
    assert [s.category for s in states] == ["todo", "in_progress", "in_review", "done"]
    [item] = await client.items("t1")
    assert (item.key, item.item_type, item.criteria) == ("ENG-12", "issue", ["Every column",
                                                                             "UTF-8"])  # fmt: skip
    await client.transition("t1", ItemRef("i1", "ENG-12"), states[1])
    assert api.bodies()[-1]["variables"] == {"id": "i1", "state": "s2"}
    with pytest.raises(ProviderError, match="did not take the comment"):
        await client.comment("t1", ItemRef("i1", "ENG-12"), "Built:", "https://aif.test")
    assert {r.headers["Authorization"] for r in api.requests} == {TOKEN}
    assert {str(r.url) for r in api.requests} == {"https://api.linear.app/graphql"}


# --- Trello ----------------------------------------------------------------------------------

TRELLO = Credential("trello", None, "key123", TOKEN)
BOARD = "a" * 24
LIST_TODO, LIST_DOING, LIST_REVIEW = "b" * 24, "c" * 24, "d" * 24
CARD = "e" * 24


async def test_trello() -> None:
    api = Provider({
        ("GET", "/1/members/me"): {"id": "m1", "fullName": "Mia"},
        ("GET", "/1/members/me/boards"): [{"id": BOARD, "name": "Roadmap"}],
        ("GET", f"/1/boards/{BOARD}/lists"): [{"id": LIST_TODO, "name": "To Do"},
                                              {"id": LIST_DOING, "name": "Doing"},
                                              {"id": LIST_REVIEW, "name": "Review"}],
        ("GET", f"/1/boards/{BOARD}/cards"): [
            {"id": CARD, "idShort": 9, "name": "Dark mode", "desc": "Themes.",
             "idList": LIST_TODO, "shortUrl": "https://trello.com/c/x",
             "dateLastActivity": "2026-11-20",
             "checklists": [{"name": "Acceptance criteria",
                             "checkItems": [{"name": "Follows the system"},
                                            {"name": "Persists"}]},
                            {"name": "Chores", "checkItems": [{"name": "not one"}]}]}],
        ("PUT", f"/1/cards/{CARD}"): {"id": CARD},
        ("POST", f"/1/cards/{CARD}/actions/comments"): {"id": "c"},
    })  # fmt: skip
    client = api.client(TRELLO)
    assert (await client.account()).name == "Mia"
    assert await client.resources() == [providers.Resource(BOARD, "Roadmap", None, "board")]
    states = await client.states(BOARD)
    assert [s.category for s in states] == ["todo", "in_progress", "in_review"]
    [card] = await client.items(BOARD)
    assert (card.key, card.status, card.criteria) == ("#9", "To Do", ["Follows the system",
                                                                      "Persists"])  # fmt: skip
    await client.transition(BOARD, ItemRef(CARD, "#9"), states[1])
    assert api.bodies()[-1] == {"idList": LIST_DOING}
    await client.comment(BOARD, ItemRef(CARD, "#9"), "Built:", "https://aif.test")
    assert api.bodies()[-1] == {"text": "Built: https://aif.test"}
    assert {r.headers["Authorization"] for r in api.requests} == {
        f'OAuth oauth_consumer_key="key123", oauth_token="{TOKEN}"'
    }
    with pytest.raises(ProviderError, match="not a Trello id"):
        await client.states("../members/me")


# --- GitHub Projects -------------------------------------------------------------------------

GITHUB = Credential("github_projects", None, None, TOKEN)


async def test_github_projects() -> None:
    api = Provider({
        ("GQL", "viewer"): {"data": {"viewer": {"id": "u", "login": "mia"}}},
        ("GQL", "Status"): {"data": {"node": {"field": {"id": "F1", "options": [
            {"id": "o1", "name": "Todo"}, {"id": "o2", "name": "In Progress"},
            {"id": "o3", "name": "In Review"}, {"id": "o4", "name": "Done"}]}}}},
        ("GQL", "Items"): {"data": {"node": {"items": {"nodes": [
            {"id": "PVTI_1", "updatedAt": "2026-11-20", "status": {"name": "Todo"},
             "content": {"__typename": "Issue", "id": "I_1", "number": 5, "title": "Audit log",
                         "body": "Acceptance criteria\n- [ ] Every change", "url":
                         "https://github.com/acme/hr/issues/5",
                         "repository": {"nameWithOwner": "acme/hr"}}},
            {"id": "PVTI_2", "updatedAt": "2026-11-20", "status": None,
             "content": {"__typename": "DraftIssue", "id": "DI_1", "title": "Idea", "body": ""}},
            {"id": "PVTI_3", "content": {"__typename": "PullRequest", "id": "PR_1"}}],
            "pageInfo": {"hasNextPage": False}}}}},
        ("GQL", "Move"): {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item":
                                                                      {"id": "PVTI_1"}}}},
        ("GQL", "Comment"): {"data": {"addComment": {"clientMutationId": None}}},
    })  # fmt: skip

    def projects(_: httpx.Request) -> dict[str, Any]:
        return {"data": {"viewer": {"login": "mia", "projectsV2": {"nodes": [
            {"id": "PVT_1", "number": 1, "title": "HR roadmap"}]},
            "organizations": {"nodes": [{"login": "acme", "projectsV2": {"nodes": [
                {"id": "PVT_2", "number": 3, "title": "Platform"}]}}]}}}}  # fmt: skip

    client = api.client(GITHUB)
    assert (await client.account()).name == "mia"
    api.routes[("GQL", "viewer")] = projects
    assert [(r.id, r.name, r.key) for r in await client.resources()] == [
        ("PVT_1", "mia: HR roadmap", "#1"), ("PVT_2", "acme: Platform", "#3")
    ]  # fmt: skip
    states = await client.states("PVT_1")
    assert states[2] == State("o3", "In Review", "in_review", {"field_id": "F1"})
    issue, draft = await client.items("PVT_1")  # the pull request is left out
    assert (issue.key, issue.item_type, issue.criteria) == ("acme/hr#5", "issue",
                                                            ["Every change"])  # fmt: skip
    assert (draft.key, draft.item_type, draft.extra) == ("draft", "item", {"content_id": None})
    await client.transition("PVT_1", ItemRef("PVTI_1", "acme/hr#5", issue.extra), states[2])
    assert api.bodies()[-1]["variables"] == {
        "project": "PVT_1", "item": "PVTI_1", "field": "F1", "option": "o3"
    }  # fmt: skip
    await client.comment("PVT_1", ItemRef("PVTI_1", "acme/hr#5", issue.extra), "Built:", "u")
    assert api.bodies()[-1]["variables"] == {"subject": "I_1", "body": "Built: u"}
    with pytest.raises(ProviderError, match="draft item cannot take comments"):
        await client.comment("PVT_1", ItemRef("PVTI_2", "draft", draft.extra), "x", "u")
    assert {r.headers["Authorization"] for r in api.requests} == {f"Bearer {TOKEN}"}


# --- failures and the outbound rules ---------------------------------------------------------


def answering(response: httpx.Response) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _: response


async def test_failures_are_said_without_the_token_or_the_body() -> None:
    def http(response: httpx.Response) -> Http:
        return Http("https://api.example.test", {"Authorization": f"Bearer {TOKEN}"},
                    transport=httpx.MockTransport(answering(response)))  # fmt: skip

    with pytest.raises(ProviderError) as refused:
        await http(httpx.Response(401, text=f"bad token {TOKEN}")).call("GET", "x")
    assert refused.value.message.startswith("the provider refused the credential (401)")
    assert TOKEN not in refused.value.message
    assert not refused.value.retryable
    with pytest.raises(ProviderError) as limited:
        await http(httpx.Response(429)).call("GET", "x")
    assert limited.value.retryable
    with pytest.raises(ProviderError) as moved:
        await http(httpx.Response(302, headers={"Location": "http://10.0.0.1/"})).call("GET", "x")
    assert moved.value.status == 302  # redirects are never followed
    with pytest.raises(ProviderError, match="refused the credential"):
        await http(httpx.Response(200, json={"errors": [{"type": "FORBIDDEN"}],
                                             "data": {"viewer": None}})).graphql("q")  # fmt: skip
    with pytest.raises(ProviderError, match="not JSON"):
        await http(httpx.Response(200, text="<html>")).call("GET", "x")


async def test_a_provider_url_that_resolves_inside_is_refused() -> None:
    async def inside(host: str, port: int) -> list[str]:
        return ["10.1.2.3"]

    client = providers.client_for(
        Credential("jira", "https://evil.atlassian.net", "me@x.test", TOKEN), resolver=inside
    )
    with pytest.raises(ProviderError, match="the provider URL is not allowed"):
        await client.account()


# --- creating items from the platform's stories (E8) -----------------------------------------

STORY = providers.Story(
    "US-0003",
    "Leave balances",
    "Show each employee's balance.",
    ["Per leave type", "Updated nightly"],
)


async def test_jira_creates_a_story_with_its_criteria() -> None:
    site = Provider({
        ("GET", "/rest/api/3/issue/createmeta/100/issuetypes"): {"issueTypes": [
            {"id": "1", "name": "Task"}, {"id": "2", "name": "Story"},
            {"id": "3", "name": "Sub-task", "subtask": True}]},
        ("POST", "/rest/api/3/issue"): {"id": "10050", "key": "HR-50"},
    })  # fmt: skip
    item = await site.client(JIRA).create("100", STORY, None)
    assert (item.external_id, item.key, item.item_type) == ("10050", "HR-50", "story")
    assert item.url == "https://acme.atlassian.net/browse/HR-50"
    fields = site.bodies()[-1]["fields"]
    assert (fields["project"], fields["issuetype"], fields["summary"]) == (
        {"id": "100"}, {"id": "2"}, "Leave balances",
    )  # fmt: skip
    kinds = [b["type"] for b in fields["description"]["content"]]
    assert kinds == ["paragraph", "heading", "bulletList", "paragraph"]
    assert item.criteria == ["Per leave type", "Updated nightly"]


async def test_azure_devops_picks_the_process_story_type() -> None:
    org = Provider({
        ("GET", "/acme/p-guid/_apis/wit/workitemtypes"): {"value": [
            {"name": "Bug"}, {"name": "Product Backlog Item"}, {"name": "Task"}]},
        ("POST", "/acme/p-guid/_apis/wit/workitems/$Product Backlog Item"): {
            "id": 77, "rev": 1, "fields": {"System.State": "New"}},
    })  # fmt: skip
    item = await org.client(ADO).create("p-guid", STORY, None)
    assert (item.key, item.status, item.item_type) == ("#77", "New", "story")
    patch = org.bodies()[-1]
    assert [op["path"] for op in patch] == [
        "/fields/System.Title",
        "/fields/System.Description",
        "/fields/Microsoft.VSTS.Common.AcceptanceCriteria",
    ]
    assert patch[2]["value"] == "<ul><li>Per leave type</li><li>Updated nightly</li></ul>"
    basic = Provider(
        {
            ("GET", "/acme/p-guid/_apis/wit/workitemtypes"): {"value": [{"name": "Issue"}]},
            ("POST", "/acme/p-guid/_apis/wit/workitems/$Issue"): {"id": 78, "fields": {}},
        }
    )
    await basic.client(ADO).create("p-guid", STORY, None)
    described = basic.bodies()[-1]
    assert len(described) == 2  # Basic's Issue: the criteria go in the description
    assert "<li>Updated nightly</li>" in described[1]["value"]


async def test_linear_trello_and_github_create_items() -> None:
    linear = Provider({("GQL", "Create"): {"data": {"issueCreate": {"success": True, "issue": {
        "id": "i9", "identifier": "ENG-40", "url": "https://linear.app/x/ENG-40",
        "updatedAt": "2026-11-21", "state": {"name": "Todo"}}}}}})  # fmt: skip
    item = await linear.client(LINEAR).create("t1", STORY, None)
    assert (item.key, item.status) == ("ENG-40", "Todo")
    body = linear.bodies()[-1]["variables"]["body"]
    assert "Acceptance criteria:\n- Per leave type\n- Updated nightly" in body
    assert body.endswith("Written in AI Factory (US-0003).")

    checklist = "f" * 24
    trello = Provider({
        ("POST", "/1/cards"): {"id": CARD, "idShort": 12, "shortUrl": "https://trello.com/c/y"},
        ("POST", "/1/checklists"): {"id": checklist},
        ("POST", f"/1/checklists/{checklist}/checkItems"): {"id": "x"},
    })  # fmt: skip
    planned = State(LIST_TODO, "To Do", "todo")
    card = await trello.client(TRELLO).create(BOARD, STORY, planned)
    assert (card.key, card.status) == ("#12", "To Do")
    bodies = trello.bodies()
    assert bodies[0]["idList"] == LIST_TODO
    assert bodies[1] == {"idCard": CARD, "name": "Acceptance criteria"}
    assert [b["name"] for b in bodies[2:]] == ["Per leave type", "Updated nightly"]

    github = Provider({
        ("GQL", "Create"): {"data": {"addProjectV2DraftIssue": {"projectItem": {
            "id": "PVTI_9", "updatedAt": "2026-11-21"}}}},
        ("GQL", "Move"): {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {
            "id": "PVTI_9"}}}},
    })  # fmt: skip
    todo = State("o1", "Todo", "todo", {"field_id": "F1"})
    draft = await github.client(GITHUB).create("PVT_1", STORY, todo)
    assert (draft.external_id, draft.key, draft.status) == ("PVTI_9", "draft", "Todo")
    assert github.bodies()[-1]["variables"]["option"] == "o1"  # placed in the planned column


# --- self-hosted tools (E11) -------------------------------------------------------------------

JIRA_DC = Credential("jira_dc", "https://jira.corp.example/jira", None, TOKEN)


async def test_jira_data_center() -> None:
    issue = {
        "id": "20001",
        "key": "OPS-3",
        "fields": {
            "summary": "Shift swaps",
            "description": "Let staff swap shifts.\r\nh3. Acceptance criteria\r\n* Both agree\r\n"
            "* A manager approves",
            "issuetype": {"name": "Story"},
            "status": {"name": "Open"},
            "updated": "2026-11-20T10:00:00.000+0000",
        },
    }
    pages = iter([
        {"issues": [issue], "startAt": 0, "total": 2},
        {"issues": [{**issue, "id": "20002", "key": "OPS-4"}], "startAt": 1, "total": 2},
    ])  # fmt: skip
    site = Provider({
        ("GET", "/jira/rest/api/2/myself"): {"key": "mia", "displayName": "Mia"},
        ("GET", "/jira/rest/api/2/project"): [{"id": "300", "key": "OPS", "name": "Operations"}],
        ("POST", "/jira/rest/api/2/search"): lambda _: next(pages),
        ("POST", "/jira/rest/api/2/issue/OPS-3/comment"): {"id": "c"},
        ("GET", "/jira/rest/api/2/issue/createmeta/300/issuetypes"): {"values": [
            {"id": "10", "name": "Story"}]},
        ("POST", "/jira/rest/api/2/issue"): {"id": "20009", "key": "OPS-9"},
    })  # fmt: skip
    client = site.client(JIRA_DC)
    assert await client.account() == providers.Account("mia", "Mia")
    assert await client.resources() == [providers.Resource("300", "Operations", "OPS")]
    items = await client.items("300")
    assert [i.key for i in items] == ["OPS-3", "OPS-4"]
    assert items[0].criteria == ["Both agree", "A manager approves"]
    assert items[0].url == "https://jira.corp.example/jira/browse/OPS-3"
    assert site.bodies()[3]["startAt"] == 1  # offsets, not page tokens
    await client.comment("300", ItemRef("20001", "OPS-3"), "Built:", "https://aif.test/r")
    assert site.bodies()[-1] == {"body": "Built: https://aif.test/r"}
    made = await client.create("300", STORY, None)
    assert made.key == "OPS-9"
    description = site.bodies()[-1]["fields"]["description"]
    assert "h3. Acceptance criteria\n* Per leave type\n* Updated nightly" in description
    assert {r.headers["Authorization"] for r in site.requests} == {f"Bearer {TOKEN}"}
    # A user name and password instead of a token: basic authentication.
    basic_auth = providers.JiraDataCenter.headers(
        Credential("jira_dc", "https://j.example", "mia", TOKEN)
    )
    assert basic_auth == {"Authorization": basic("mia", TOKEN)}


async def test_azure_devops_server_uses_the_servers_api_version() -> None:
    server = Provider({
        ("GET", "/tfs/DefaultCollection/_apis/projects"): {"value": [{"id": "p", "name": "HR"}]},
        ("GET", "/tfs/DefaultCollection/_apis/connectionData"): {"authenticatedUser": {
            "id": "u", "providerDisplayName": "Mia"}},
    })  # fmt: skip
    client = server.client(
        Credential("azure_devops", "https://ado.corp.example/tfs/DefaultCollection", None, TOKEN)
    )
    await client.resources()
    await client.account()
    assert [r.url.params["api-version"] for r in server.requests] == ["7.0", "7.0-preview.1"]
    cloud = Provider({("GET", "/acme/_apis/projects"): {"value": []}})
    await cloud.client(ADO).resources()
    assert cloud.requests[0].url.params["api-version"] == "7.1"


def test_self_hosted_urls() -> None:
    assert providers.normalize_base_url("jira_dc", "https://jira.corp.example/jira/") == (
        "https://jira.corp.example/jira"
    )
    with pytest.raises(ValueError, match="Give the Jira base URL"):
        providers.normalize_base_url("jira_dc", "http://jira.corp.example")
    assert providers.normalize_base_url(
        "jira_dc", "http://jira.internal:8080", allow_http=True
    ) == ("http://jira.internal:8080")
    assert providers.normalize_base_url(
        "azure_devops", "https://ado.corp.example/tfs/DefaultCollection"
    ) == ("https://ado.corp.example/tfs/DefaultCollection")


async def test_private_addresses_only_with_the_operators_opt_in() -> None:
    async def inside(host: str, port: int) -> list[str]:
        return ["10.20.30.40"]

    refused = Http("https://jira.internal", {}, resolver=inside)
    with pytest.raises(ProviderError, match="not allowed"):
        await refused._check()
    allowed = Http("https://jira.internal", {}, resolver=inside, allow_private=True)
    checked = await allowed._check()
    assert checked.addresses == ("10.20.30.40",)
    assert checked.private_allowed


# --- webhooks registered in the tool (E12) -----------------------------------------------------

HOOK = "https://factory.example.test/api/v1/integrations/webhooks/p1/" + "s" * 43


async def test_webhooks_are_registered_and_removed_in_each_tool() -> None:
    trello = Provider({
        ("POST", "/1/webhooks"): {"id": "9" * 24},
        ("DELETE", f"/1/webhooks/{'9' * 24}"): {},
    })  # fmt: skip
    board = providers.Resource(BOARD, "Roadmap", None, "board")
    assert await trello.client(TRELLO).register_webhook(board, HOOK) == "9" * 24
    assert trello.bodies()[0] == {
        "callbackURL": HOOK,
        "idModel": BOARD,
        "description": "AI Factory",
    }
    await trello.client(TRELLO).unregister_webhook(board, "9" * 24)
    assert trello.requests[-1].method == "DELETE"

    linear = Provider({
        ("GQL", "Hook"): {"data": {"webhookCreate": {"success": True, "webhook": {"id": "w1"}}}},
        ("GQL", "Unhook"): {"data": {"webhookDelete": {"success": True}}},
    })  # fmt: skip
    team = providers.Resource("t1", "Engineering", "ENG", "team")
    assert await linear.client(LINEAR).register_webhook(team, HOOK) == "w1"
    assert linear.bodies()[0]["variables"] == {"url": HOOK, "team": "t1"}
    await linear.client(LINEAR).unregister_webhook(team, "w1")

    ado = Provider({
        ("POST", "/acme/_apis/hooks/subscriptions"): lambda r: httpx.Response(
            200, json={"id": "sub-" + json.loads(r.content)["eventType"]}
        ),
        ("DELETE", "/acme/_apis/hooks/subscriptions/sub-workitem.created"): {},
        ("DELETE", "/acme/_apis/hooks/subscriptions/sub-workitem.updated"): {},
    })  # fmt: skip
    project = providers.Resource("p-guid", "HRMS")
    remote = await ado.client(ADO).register_webhook(project, HOOK)
    assert remote == "sub-workitem.created,sub-workitem.updated"
    body = ado.bodies()[0]
    assert (body["publisherInputs"], body["consumerInputs"]) == ({"projectId": "p-guid"},
                                                                 {"url": HOOK})  # fmt: skip
    await ado.client(ADO).unregister_webhook(project, remote)
    assert [r.method for r in ado.requests[-2:]] == ["DELETE", "DELETE"]


async def test_jira_registers_through_the_api_its_credential_allows() -> None:
    site = Provider({
        ("POST", "/rest/webhooks/1.0/webhook"): {
            "self": "https://acme.atlassian.net/rest/webhooks/1.0/webhook/7"},
        ("DELETE", "/rest/webhooks/1.0/webhook/7"): httpx.Response(204),
    })  # fmt: skip
    project = providers.Resource("100", "HRMS", "HR")
    assert await site.client(JIRA).register_webhook(project, HOOK) == "admin:7"
    sent = site.bodies()[0]
    assert sent["filters"] == {"issue-related-events-section": "project = 100"}
    assert sent["excludeBody"] is True
    await site.client(JIRA).unregister_webhook(project, "admin:7")
    # A signed-in app: Jira Cloud's dynamic webhooks, renewed before they lapse.
    app = Provider({
        ("POST", "/ex/jira/c-2/rest/api/3/webhook"): {
            "webhookRegistrationResult": [{"createdWebhookId": 1001}]},
        ("PUT", "/ex/jira/c-2/rest/api/3/webhook/refresh"): {},
        ("DELETE", "/ex/jira/c-2/rest/api/3/webhook"): httpx.Response(202),
    })  # fmt: skip
    signed_in = app.client(
        Credential("jira", "https://acme.atlassian.net", None, TOKEN, oauth=True,
                   api_base="https://api.atlassian.com/ex/jira/c-2")
    )  # fmt: skip
    assert await signed_in.register_webhook(project, HOOK) == "dynamic:1001"
    assert app.bodies()[0]["webhooks"][0]["jqlFilter"] == "project = 100"
    assert isinstance(signed_in, providers.Jira)
    await signed_in.renew_webhook("dynamic:1001")
    assert app.bodies()[-1] == {"webhookIds": [1001]}
    await signed_in.unregister_webhook(project, "dynamic:1001")


async def test_github_registers_organization_webhooks_only() -> None:
    org = Provider({
        ("POST", "/orgs/acme/hooks"): {"id": 55},
        ("DELETE", "/orgs/acme/hooks/55"): httpx.Response(204),
        ("POST", "/orgs/mia/hooks"): httpx.Response(404),
    })  # fmt: skip
    client = org.client(GITHUB)
    platform = providers.Resource("PVT_2", "acme: Platform", "#3")
    assert await client.register_webhook(platform, HOOK) == "acme/55"
    assert org.bodies()[0]["events"] == ["projects_v2_item"]
    await client.unregister_webhook(platform, "acme/55")
    with pytest.raises(ProviderError, match="organization projects only"):
        await client.register_webhook(providers.Resource("PVT_1", "mia: HR roadmap"), HOOK)

"""The five project-management providers behind one interface (17 §6, FR-EXT-12..14; E5).

Each client authenticates with the user's own token (sent only in a header) and does six things:
who the token belongs to (:meth:`account`), what it can reach (:meth:`resources`: Jira and Azure
DevOps projects, Linear teams, Trello boards, GitHub projects), a resource's workflow states
(:meth:`states`), its items (:meth:`items`, at most :data:`MAX_ITEMS`), and, for an item, moving it
to a state (:meth:`transition`) and commenting on it (:meth:`comment`).

- Jira Cloud: REST v3, basic auth with the account e-mail and an API token.
- Azure DevOps: REST 7.1 (WIQL, work items), basic auth with a personal access token.
- Linear: GraphQL with a personal API key.
- Trello: REST with an API key and a token in the ``Authorization`` header.
- GitHub Projects v2: GraphQL with a personal access token (``project`` and ``repo`` scopes).
"""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

import httpx

from aifp.core.netguard import Resolver, system_resolver
from aifp.core.provider_http import Http, ProviderError
from aifp.integrations.text import (
    MAX_DESCRIPTION,
    adf_text,
    clip,
    criteria,
    html_text,
    unique_criteria,
    wiki_text,
)

PROVIDERS = ("jira", "jira_dc", "azure_devops", "linear", "trello", "github_projects", "figma")
# Connected only to be read by agents (design.view), never bound to a project's work items.
NOT_BINDABLE = frozenset({"figma"})
LABELS = {
    "jira": "Jira Cloud",
    "jira_dc": "Jira Data Center",
    "azure_devops": "Azure DevOps",
    "linear": "Linear",
    "trello": "Trello",
    "github_projects": "GitHub Projects",
    "figma": "Figma",
}
FIXED_URLS = {
    "figma": "https://api.figma.com",
    "linear": "https://api.linear.app/graphql",
    "trello": "https://api.trello.com/1",
    "github_projects": "https://api.github.com/graphql",
}
NEEDS_USERNAME = {"jira": "the account's e-mail address", "trello": "the Trello API key"}
MAX_ITEMS = 500
MAX_RESOURCES = 200
PLATFORM_STATES = ("planned", "in_progress", "in_review", "done")

_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:=+/\-]{1,200}$")


@dataclass(frozen=True, slots=True)
class Credential:
    provider: str
    base_url: str | None
    username: str | None
    token: str
    # An OAuth sign-in (E7): the token is a bearer token, and the API may live elsewhere than
    # the site (Jira Cloud: api.atlassian.com/ex/jira/<cloud id>).
    oauth: bool = False
    api_base: str | None = None
    # A GitHub App installation (E14): whose projects the installation token reaches.
    app_owner: str | None = None
    app_owner_kind: str | None = None  # Organization | User


def _bearer(credential: Credential) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential.token}"}


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class Resource:
    id: str
    name: str
    key: str | None = None
    kind: str = "project"

    def as_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "key": self.key, "kind": self.kind}


@dataclass(frozen=True, slots=True)
class State:
    id: str
    name: str
    category: str | None = None  # todo | in_progress | in_review | done | other
    extra: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "category": self.category, "extra": self.extra}

    @classmethod
    def of(cls, data: dict[str, Any]) -> State:
        return cls(
            str(data["id"]), str(data["name"]), data.get("category"), dict(data.get("extra") or {})
        )


@dataclass(frozen=True, slots=True)
class Item:
    external_id: str
    key: str
    url: str | None
    item_type: str  # epic | story | task | bug | issue | card | item
    title: str
    description: str
    criteria: list[str]
    status: str | None
    parent_external_id: str | None
    revision: str | None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Story:
    """A requirement of the platform to create as an item in the tool (E8)."""

    key: str  # the requirement's key, US-0003
    title: str
    description: str
    criteria: list[str]

    def markdown(self) -> str:
        """The description with its criteria, for tools that read Markdown."""
        parts = [self.description.strip()] if self.description.strip() else []
        if self.criteria:
            parts.append("Acceptance criteria:\n" + "\n".join(f"- {c}" for c in self.criteria))
        parts.append(f"Written in AI Factory ({self.key}).")
        return "\n\n".join(parts)

    def html(self, *, with_criteria: bool) -> str:
        body = f"<div>{html.escape(self.description.strip())}</div>" if self.description else ""
        if with_criteria and self.criteria:
            items = "".join(f"<li>{html.escape(c)}</li>" for c in self.criteria)
            body += f"<h3>Acceptance criteria</h3><ul>{items}</ul>"
        return body + f"<p>Written in AI Factory ({html.escape(self.key)}).</p>"

    def criteria_html(self) -> str:
        return "<ul>" + "".join(f"<li>{html.escape(c)}</li>" for c in self.criteria) + "</ul>"


@dataclass(frozen=True, slots=True)
class ItemRef:
    """What a status update or comment needs of a stored item."""

    external_id: str
    key: str
    extra: dict[str, Any] = field(default_factory=dict)


class Client(Protocol):
    provider: str

    async def account(self) -> Account: ...
    async def resources(self) -> list[Resource]: ...
    async def states(self, resource_id: str) -> list[State]: ...
    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]: ...
    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None: ...
    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None: ...
    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item: ...
    async def register_webhook(self, resource: Resource, url: str) -> str: ...
    async def unregister_webhook(self, resource: Resource, remote_id: str) -> None: ...


def _created(story: Story, external_id: str, key: str, url: str | None, item_type: str,
             status: str | None, revision: str | None, extra: dict[str, Any] | None = None
             ) -> Item:  # fmt: skip
    return Item(
        external_id=external_id,
        key=key,
        url=url,
        item_type=item_type,
        title=_title(story.title),
        description=_description(story.markdown()),
        criteria=list(story.criteria),
        status=status,
        parent_external_id=None,
        revision=revision,
        extra=extra or {},
    )


def _safe(value: str, what: str) -> str:
    if not _SAFE_ID.fullmatch(value):
        raise ProviderError(f"the {what} {value[:40]!r} is not a valid identifier")
    return value


def _title(value: Any) -> str:
    return clip(str(value or "").replace("\n", " "), 300) or "(untitled)"


def _description(value: str) -> str:
    return clip(value, MAX_DESCRIPTION)


def _category(name: str) -> str:
    lower = name.lower()
    if any(w in lower for w in ("review", "test", "qa", "verify", "resolved")):
        return "in_review"
    if any(w in lower for w in ("progress", "doing", "active", "started", "committed")):
        return "in_progress"
    if any(w in lower for w in ("done", "closed", "complete", "shipped", "released")):
        return "done"
    if any(w in lower for w in ("to do", "todo", "backlog", "new", "open", "planned", "proposed")):
        return "todo"
    return "other"


def default_status_map(states: list[State]) -> dict[str, str | None]:
    """The provider state each platform state goes to, guessed from the states' categories and
    names; the person may change it."""
    wanted = {"planned": "todo", "in_progress": "in_progress", "in_review": "in_review",
              "done": "done"}  # fmt: skip
    mapping: dict[str, str | None] = {}
    for platform, category in wanted.items():
        match = next((s for s in states if s.category == category), None)
        if match is None:
            match = next((s for s in states if _category(s.name) == category), None)
        mapping[platform] = match.id if match else None
    return mapping


def normalize_base_url(provider: str, base_url: str | None, *, allow_http: bool = False) -> str:
    """The base URL a connection calls; refuses what cannot be one (the worker checks the host
    again before every call). ``allow_http``: a self-hosted tool on a private network, where the
    operator allowed private addresses (E11)."""
    if provider in FIXED_URLS:
        return FIXED_URLS[provider]
    value = (base_url or "").strip().rstrip("/")
    parts = urlsplit(value)
    schemes = {"https", "http"} if allow_http else {"https"}
    if parts.scheme not in schemes or not parts.hostname or parts.query or parts.fragment:
        what = {
            "jira": "site URL (https://<site>.atlassian.net)",
            "jira_dc": "Jira base URL (https://jira.your-company.com)",
        }.get(provider, "organization URL (https://dev.azure.com/<organization>, or a server's "
                        "collection URL)")  # fmt: skip
        raise ValueError(f"Give the {what}")
    if parts.username or parts.password:
        raise ValueError("Credentials must not be part of the URL")
    if provider == "jira":
        return f"https://{parts.hostname}"
    path = parts.path.strip("/")
    origin = f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}"
    if provider == "jira_dc":
        return origin + (f"/{path}" if path else "")  # a context path such as /jira is kept
    if parts.hostname == "dev.azure.com":
        organization = path.split("/")[0] if path else ""
        if not organization:
            raise ValueError("Give the organization URL (https://dev.azure.com/<organization>)")
        return f"https://dev.azure.com/{organization}"
    return origin + (f"/{path}" if path else "")


# --- Jira Cloud ------------------------------------------------------------------------------


def _jira_type(name: str) -> str:
    lower = name.lower()
    if lower == "epic":
        return "epic"
    if lower in {"story", "user story"}:
        return "story"
    if lower == "bug":
        return "bug"
    if lower in {"task", "sub-task", "subtask"}:
        return "task"
    return "item"


JIRA_EVENTS = ("jira:issue_created", "jira:issue_updated", "jira:issue_deleted")


class Jira:
    provider = "jira"
    api = "rest/api/3"
    FIELDS = ("summary", "description", "issuetype", "status", "parent", "updated")

    def __init__(self, credential: Credential, http: Http) -> None:
        self.site = (credential.base_url or "").rstrip("/")
        self.http = http
        self.signed_in = credential.oauth

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        if credential.oauth:
            return _bearer(credential)
        pair = f"{credential.username or ''}:{credential.token}".encode()
        return {"Authorization": "Basic " + base64.b64encode(pair).decode()}

    async def account(self) -> Account:
        me = await self.http.call("GET", f"{self.api}/myself") or {}
        return Account(
            str(me.get("accountId") or ""),
            str(me.get("displayName") or me.get("emailAddress") or "Jira account"),
        )

    async def resources(self) -> list[Resource]:
        out: list[Resource] = []
        start = 0
        while len(out) < MAX_RESOURCES:
            page = await self.http.call(
                "GET", f"{self.api}/project/search", params={"startAt": start, "maxResults": 50}
            )
            values = (page or {}).get("values") or []
            out += [
                Resource(str(p["id"]), str(p.get("name") or p.get("key")), p.get("key"))
                for p in values
                if p.get("id")
            ]
            if (page or {}).get("isLast", True) or not values:
                break
            start += len(values)
        return out[:MAX_RESOURCES]

    async def states(self, resource_id: str) -> list[State]:
        answer = await self.http.call(
            "GET", f"{self.api}/project/{quote(_safe(resource_id, 'project'))}/statuses"
        )
        found: dict[str, State] = {}
        for issue_type in answer or []:
            for status in issue_type.get("statuses") or []:
                key = str((status.get("statusCategory") or {}).get("key") or "")
                category = {"new": "todo", "indeterminate": "in_progress", "done": "done"}.get(key)
                name = str(status.get("name") or "")
                if _category(name) == "in_review":
                    category = "in_review"
                found.setdefault(str(status["id"]), State(str(status["id"]), name, category))
        return list(found.values())

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        body: dict[str, Any] = {
            "jql": f"project = {_safe(resource_id, 'project')} ORDER BY updated DESC",
            "fields": list(self.FIELDS),
            "maxResults": 100,
        }
        out: list[Item] = []
        while len(out) < limit:
            page = await self.http.call("POST", f"{self.api}/search/jql", json_body=body) or {}
            out += [self._item(issue) for issue in page.get("issues") or []]
            token = page.get("nextPageToken")
            if page.get("isLast", True) or not token:
                break
            body["nextPageToken"] = token
        return out[:limit]

    def _item(self, issue: dict[str, Any]) -> Item:
        fields = issue.get("fields") or {}
        description = adf_text(fields.get("description"))
        key = str(issue.get("key") or issue.get("id"))
        return Item(
            external_id=str(issue["id"]),
            key=key,
            url=f"{self.site}/browse/{key}",
            item_type=_jira_type(str((fields.get("issuetype") or {}).get("name") or "")),
            title=_title(fields.get("summary")),
            description=_description(description),
            criteria=criteria(description),
            status=(fields.get("status") or {}).get("name"),
            parent_external_id=str((fields.get("parent") or {}).get("id") or "") or None,
            revision=fields.get("updated"),
        )

    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None:
        path = f"{self.api}/issue/{quote(_safe(item.key, 'issue key'))}/transitions"
        answer = await self.http.call("GET", path) or {}
        options = answer.get("transitions") or []
        chosen = next((t for t in options if str((t.get("to") or {}).get("id")) == state.id), None)
        if chosen is None:
            chosen = next(
                (t for t in options
                 if str((t.get("to") or {}).get("name") or "").lower() == state.name.lower()),
                None,
            )  # fmt: skip
        if chosen is None:
            raise ProviderError(f"no transition of {item.key} leads to {state.name}")
        await self.http.call("POST", path, json_body={"transition": {"id": str(chosen["id"])}})

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        project = quote(_safe(resource_id, "project"))
        types = await self.http.call("GET", f"{self.api}/issue/createmeta/{project}/issuetypes")
        listed = [t for t in (types or {}).get("issueTypes") or (types or {}).get("values") or []
                  if isinstance(t, dict) and not t.get("subtask")]  # fmt: skip
        chosen = next(
            (t for name in ("Story", "Task") for t in listed if t.get("name") == name),
            listed[0] if listed else None,
        )
        if chosen is None:
            raise ProviderError("the Jira project has no issue type to create items with")

        def text_(value: str) -> list[dict[str, Any]]:
            return [{"type": "text", "text": value}]

        content: list[dict[str, Any]] = []
        if story.description.strip():
            content.append({"type": "paragraph", "content": text_(story.description.strip())})
        if story.criteria:
            content.append(
                {"type": "heading", "attrs": {"level": 3}, "content": text_("Acceptance criteria")}
            )
            content.append({"type": "bulletList", "content": [
                {"type": "listItem", "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": c}]}]}
                for c in story.criteria]})  # fmt: skip
        content.append({"type": "paragraph", "content": [
            {"type": "text", "text": f"Written in AI Factory ({story.key})."}]})  # fmt: skip
        made = await self.http.call(
            "POST",
            f"{self.api}/issue",
            json_body={"fields": {
                "project": {"id": resource_id},
                "summary": _title(story.title),
                "issuetype": {"id": str(chosen["id"])},
                "description": {"type": "doc", "version": 1, "content": content},
            }},
        ) or {}  # fmt: skip
        key = str(made.get("key") or made.get("id"))
        return _created(story, str(made["id"]), key, f"{self.site}/browse/{key}",
                        _jira_type(str(chosen.get("name") or "")), None, None)  # fmt: skip

    async def register_webhook(self, resource: Resource, url: str) -> str:
        project = _safe(resource.id, "project")
        if self.signed_in:
            # An OAuth app's dynamic webhook (Jira Cloud): it lapses after 30 days unless renewed.
            made = await self.http.call(
                "POST",
                f"{self.api}/webhook",
                json_body={
                    "url": url,
                    "webhooks": [
                        {"events": list(JIRA_EVENTS), "jqlFilter": f"project = {project}"}
                    ],
                },
            ) or {}  # fmt: skip
            results = made.get("webhookRegistrationResult") or []
            created = next(
                (r.get("createdWebhookId") for r in results if r.get("createdWebhookId")), None
            )
            if created is None:
                errors = [e for r in results for e in r.get("errors") or []]
                raise ProviderError(
                    f"Jira did not register the webhook ({'; '.join(errors)[:200]})"
                )
            return f"dynamic:{created}"
        # A token's account: the admin webhooks API (a Jira administrator's token).
        made = await self.http.call(
            "POST",
            "rest/webhooks/1.0/webhook",
            json_body={
                "name": "AI Factory",
                "url": url,
                "events": list(JIRA_EVENTS),
                "filters": {"issue-related-events-section": f"project = {project}"},
                "excludeBody": True,
            },
        ) or {}  # fmt: skip
        location = str(made.get("self") or "")
        remote = location.rstrip("/").rsplit("/", 1)[-1] if location else str(made.get("id") or "")
        if not remote:
            raise ProviderError("Jira did not say which webhook it created")
        return f"admin:{remote}"

    async def unregister_webhook(self, resource: Resource, remote_id: str) -> None:
        kind, _, number = remote_id.partition(":")
        if kind == "dynamic":
            await self.http.call(
                "DELETE", f"{self.api}/webhook", json_body={"webhookIds": [int(number)]}
            )
        else:
            await self.http.call(
                "DELETE", f"rest/webhooks/1.0/webhook/{quote(_safe(number, 'webhook'))}"
            )

    async def renew_webhook(self, remote_id: str) -> None:
        """A dynamic webhook lapses after 30 days: renewing it starts them again."""
        kind, _, number = remote_id.partition(":")
        if kind == "dynamic":
            await self.http.call(
                "PUT", f"{self.api}/webhook/refresh", json_body={"webhookIds": [int(number)]}
            )

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        paragraph = [
            {"type": "text", "text": f"{text} "},
            {"type": "text", "text": link, "marks": [{"type": "link", "attrs": {"href": link}}]},
        ]
        await self.http.call(
            "POST",
            f"{self.api}/issue/{quote(_safe(item.key, 'issue key'))}/comment",
            json_body={"body": {"type": "doc", "version": 1,
                                "content": [{"type": "paragraph", "content": paragraph}]}},
        )  # fmt: skip


# --- Jira Data Center (E11) ---------------------------------------------------------------------


class JiraDataCenter(Jira):
    """Jira Data Center or Server: REST v2, a personal access token as a bearer token (or a user
    name and password, basic), descriptions in wiki markup, and the issue search by offsets."""

    provider = "jira_dc"
    api = "rest/api/2"

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        if credential.username:
            pair = f"{credential.username}:{credential.token}".encode()
            return {"Authorization": "Basic " + base64.b64encode(pair).decode()}
        return _bearer(credential)

    async def account(self) -> Account:
        me = await self.http.call("GET", f"{self.api}/myself") or {}
        return Account(
            str(me.get("key") or me.get("name") or ""),
            str(me.get("displayName") or me.get("name") or "Jira account"),
        )

    async def resources(self) -> list[Resource]:
        projects = await self.http.call("GET", f"{self.api}/project") or []
        return [
            Resource(str(p["id"]), str(p.get("name") or p.get("key")), p.get("key"))
            for p in projects[:MAX_RESOURCES]
            if isinstance(p, dict) and p.get("id")
        ]

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        out: list[Item] = []
        start = 0
        while len(out) < limit:
            page = await self.http.call(
                "POST",
                f"{self.api}/search",
                json_body={
                    "jql": f"project = {_safe(resource_id, 'project')} ORDER BY updated DESC",
                    "fields": list(self.FIELDS),
                    "startAt": start,
                    "maxResults": 100,
                },
            ) or {}  # fmt: skip
            issues = page.get("issues") or []
            out += [self._item(issue) for issue in issues]
            start += len(issues)
            if not issues or start >= int(page.get("total") or 0):
                break
        return out[:limit]

    def _item(self, issue: dict[str, Any]) -> Item:
        fields = issue.get("fields") or {}
        description = wiki_text(fields.get("description"))
        key = str(issue.get("key") or issue.get("id"))
        return Item(
            external_id=str(issue["id"]),
            key=key,
            url=f"{self.site}/browse/{key}",
            item_type=_jira_type(str((fields.get("issuetype") or {}).get("name") or "")),
            title=_title(fields.get("summary")),
            description=_description(description),
            criteria=criteria(description),
            status=(fields.get("status") or {}).get("name"),
            parent_external_id=str((fields.get("parent") or {}).get("id") or "") or None,
            revision=fields.get("updated"),
        )

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        project = quote(_safe(resource_id, "project"))
        types = await self.http.call("GET", f"{self.api}/issue/createmeta/{project}/issuetypes")
        listed = [t for t in (types or {}).get("values") or (types or {}).get("issueTypes") or []
                  if isinstance(t, dict) and not t.get("subtask")]  # fmt: skip
        chosen = next(
            (t for name in ("Story", "Task") for t in listed if t.get("name") == name),
            listed[0] if listed else None,
        )
        if chosen is None:
            raise ProviderError("the Jira project has no issue type to create items with")
        parts = [story.description.strip()] if story.description.strip() else []
        if story.criteria:
            parts.append("h3. Acceptance criteria\n" + "\n".join(f"* {c}" for c in story.criteria))
        parts.append(f"Written in AI Factory ({story.key}).")
        made = await self.http.call(
            "POST",
            f"{self.api}/issue",
            json_body={"fields": {
                "project": {"id": resource_id},
                "summary": _title(story.title),
                "issuetype": {"id": str(chosen["id"])},
                "description": "\n\n".join(parts),
            }},
        ) or {}  # fmt: skip
        key = str(made.get("key") or made.get("id"))
        return _created(story, str(made["id"]), key, f"{self.site}/browse/{key}",
                        _jira_type(str(chosen.get("name") or "")), None, None)  # fmt: skip

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        await self.http.call(
            "POST",
            f"{self.api}/issue/{quote(_safe(item.key, 'issue key'))}/comment",
            json_body={"body": f"{text} {link}"},
        )


# --- Azure DevOps ----------------------------------------------------------------------------

_ADO_TYPES = {
    "epic": "epic", "feature": "epic", "user story": "story", "product backlog item": "story",
    "requirement": "story", "bug": "bug", "issue": "bug", "task": "task",
}  # fmt: skip
_ADO_SKIPPED = ("Test Case", "Test Plan", "Test Suite", "Shared Steps", "Shared Parameter",
                "Code Review Request", "Code Review Response", "Feedback Request",
                "Feedback Response")  # fmt: skip


class AzureDevOps:
    provider = "azure_devops"
    FIELDS = ("System.Id", "System.Title", "System.Description", "System.WorkItemType",
              "System.State", "System.Parent", "System.ChangedDate",
              "Microsoft.VSTS.Common.AcceptanceCriteria")  # fmt: skip

    def __init__(self, credential: Credential, http: Http) -> None:
        self.organization_url = (credential.base_url or "").rstrip("/")
        self.http = http
        host = (urlsplit(self.organization_url).hostname or "").lower()
        cloud = host == "dev.azure.com" or host.endswith(".visualstudio.com")
        # Azure DevOps Server (E11) answers 7.0; the cloud 7.1.
        version = "7.1" if cloud else "7.0"
        self.API = {"api-version": version}
        self.preview = f"{version}-preview.1"
        self.comments = "7.1-preview.4" if cloud else "7.0-preview.3"

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        if credential.oauth:
            return _bearer(credential)
        return {
            "Authorization": "Basic " + base64.b64encode(f":{credential.token}".encode()).decode()
        }

    async def account(self) -> Account:
        data = await self.http.call(
            "GET", "_apis/connectionData", params={"api-version": self.preview}
        ) or {}  # fmt: skip
        user = data.get("authenticatedUser") or {}
        return Account(
            str(user.get("id") or ""),
            str(user.get("providerDisplayName") or user.get("customDisplayName") or "Azure DevOps"),
        )

    async def resources(self) -> list[Resource]:
        data = await self.http.call(
            "GET", "_apis/projects", params={**self.API, "$top": MAX_RESOURCES}
        ) or {}  # fmt: skip
        return [
            Resource(str(p["id"]), str(p.get("name") or p["id"]))
            for p in data.get("value") or []
            if p.get("id")
        ]

    async def states(self, resource_id: str) -> list[State]:
        project = quote(_safe(resource_id, "project"))
        data = await self.http.call("GET", f"{project}/_apis/wit/workitemtypes", params=self.API)
        found: dict[str, State] = {}
        categories = {"proposed": "todo", "inprogress": "in_progress", "resolved": "in_review",
                      "completed": "done"}  # fmt: skip
        for kind in (data or {}).get("value") or []:
            if kind.get("name") in _ADO_SKIPPED:
                continue
            for state in kind.get("states") or []:
                name = str(state.get("name") or "")
                category = categories.get(str(state.get("category") or "").lower(), "other")
                if name and name.lower() != "removed":
                    found.setdefault(name.lower(), State(name, name, category))
        return list(found.values())

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        project = quote(_safe(resource_id, "project"))
        skipped = ", ".join(f"'{t}'" for t in _ADO_SKIPPED)
        query = (  # WIQL to the provider, from constants only
            "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "  # noqa: S608
            f"AND [System.State] <> 'Removed' AND [System.WorkItemType] NOT IN ({skipped}) "
            "ORDER BY [System.ChangedDate] DESC"
        )
        found = await self.http.call(
            "POST", f"{project}/_apis/wit/wiql", params={**self.API, "$top": limit},
            json_body={"query": query},
        ) or {}  # fmt: skip
        ids = [int(w["id"]) for w in found.get("workItems") or [] if w.get("id")][:limit]
        out: list[Item] = []
        for start in range(0, len(ids), 200):
            batch = await self.http.call(
                "POST", f"{project}/_apis/wit/workitemsbatch", params=self.API,
                json_body={"ids": ids[start:start + 200], "fields": list(self.FIELDS)},
            ) or {}  # fmt: skip
            out += [self._item(w) for w in batch.get("value") or []]
        return out

    def _item(self, work_item: dict[str, Any]) -> Item:
        fields = work_item.get("fields") or {}
        description = html_text(fields.get("System.Description"))
        accepted = html_text(fields.get("Microsoft.VSTS.Common.AcceptanceCriteria"))
        listed = [line[2:] if line.startswith("- ") else line for line in accepted.splitlines()]
        found = unique_criteria([line for line in listed if line.strip()]) or criteria(description)
        number = str(work_item.get("id"))
        parent = fields.get("System.Parent")
        return Item(
            external_id=number,
            key=f"#{number}",
            url=f"{self.organization_url}/_workitems/edit/{number}",
            item_type=_ADO_TYPES.get(str(fields.get("System.WorkItemType") or "").lower(), "item"),
            title=_title(fields.get("System.Title")),
            description=_description(description),
            criteria=found,
            status=fields.get("System.State"),
            parent_external_id=str(parent) if parent else None,
            revision=str(work_item.get("rev") or fields.get("System.ChangedDate") or "") or None,
        )

    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None:
        await self.http.call(
            "PATCH",
            f"_apis/wit/workitems/{quote(_safe(item.external_id, 'work item'))}",
            params=self.API,
            json_body=[{"op": "add", "path": "/fields/System.State", "value": state.name}],
            content_type="application/json-patch+json",
        )

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        project = quote(_safe(resource_id, "project"))
        kinds = await self.http.call("GET", f"{project}/_apis/wit/workitemtypes", params=self.API)
        names = {str(k.get("name")) for k in (kinds or {}).get("value") or []}
        kind = next(
            (n for n in ("User Story", "Product Backlog Item", "Requirement", "Issue")
             if n in names),
            None,
        )  # fmt: skip
        if kind is None:
            raise ProviderError("the Azure DevOps project has no story work item type")
        # The Basic process's Issue has no acceptance criteria field: they go in the description.
        has_criteria = kind != "Issue"
        patch = [
            {"op": "add", "path": "/fields/System.Title", "value": _title(story.title)},
            {"op": "add", "path": "/fields/System.Description",
             "value": story.html(with_criteria=not has_criteria)},
        ]  # fmt: skip
        if has_criteria and story.criteria:
            patch.append({"op": "add", "path": "/fields/Microsoft.VSTS.Common.AcceptanceCriteria",
                          "value": story.criteria_html()})  # fmt: skip
        made = await self.http.call(
            "POST", f"{project}/_apis/wit/workitems/${quote(kind)}", params=self.API,
            json_body=patch, content_type="application/json-patch+json",
        ) or {}  # fmt: skip
        number = str(made["id"])
        fields = made.get("fields") or {}
        return _created(story, number, f"#{number}",
                        f"{self.organization_url}/_workitems/edit/{number}",
                        _ADO_TYPES.get(kind.lower(), "story"), fields.get("System.State"),
                        str(made.get("rev") or "") or None)  # fmt: skip

    async def register_webhook(self, resource: Resource, url: str) -> str:
        made: list[str] = []
        for event in ("workitem.created", "workitem.updated"):
            answer = await self.http.call(
                "POST", "_apis/hooks/subscriptions", params=self.API,
                json_body={"publisherId": "tfs", "eventType": event, "resourceVersion": "1.0",
                           "consumerId": "webHooks", "consumerActionId": "httpRequest",
                           "publisherInputs": {"projectId": resource.id},
                           "consumerInputs": {"url": url}},
            ) or {}  # fmt: skip
            if not answer.get("id"):
                raise ProviderError("Azure DevOps did not create the service hook")
            made.append(str(answer["id"]))
        return ",".join(made)

    async def unregister_webhook(self, resource: Resource, remote_id: str) -> None:
        for subscription in [x for x in remote_id.split(",") if x]:
            await self.http.call(
                "DELETE",
                f"_apis/hooks/subscriptions/{quote(_safe(subscription, 'subscription'))}",
                params=self.API,
            )

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        project = quote(_safe(resource_id, "project"))
        target = quote(_safe(item.external_id, "work item"))
        body = f'{html.escape(text)} <a href="{html.escape(link)}">{html.escape(link)}</a>'
        await self.http.call(
            "POST", f"{project}/_apis/wit/workItems/{target}/comments",
            params={"api-version": self.comments}, json_body={"text": body},
        )  # fmt: skip


# --- Linear ----------------------------------------------------------------------------------


class Linear:
    provider = "linear"
    ISSUES = """
      query Issues($team: ID!, $after: String) {
        issues(first: 100, after: $after, filter: {team: {id: {eq: $team}}}) {
          nodes { id identifier title description url updatedAt state { id name } parent { id } }
          pageInfo { hasNextPage endCursor }
        }
      }"""

    def __init__(self, credential: Credential, http: Http) -> None:
        self.http = http

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        # A personal API key goes as it is; an OAuth token as a bearer token.
        return _bearer(credential) if credential.oauth else {"Authorization": credential.token}

    async def account(self) -> Account:
        data = await self.http.graphql("query { viewer { id name email } }")
        viewer = data.get("viewer") or {}
        return Account(str(viewer.get("id") or ""), str(viewer.get("name") or viewer.get("email")))

    async def resources(self) -> list[Resource]:
        data = await self.http.graphql("query { teams(first: 100) { nodes { id key name } } }")
        return [Resource(str(t["id"]), str(t.get("name") or t.get("key")), t.get("key"), "team")
                for t in (data.get("teams") or {}).get("nodes") or []]  # fmt: skip

    async def states(self, resource_id: str) -> list[State]:
        data = await self.http.graphql(
            "query States($team: String!) { "
            "team(id: $team) { states { nodes { id name type } } } }",
            {"team": resource_id},
        )
        kinds = {"backlog": "todo", "unstarted": "todo", "started": "in_progress",
                 "completed": "done", "canceled": "other"}  # fmt: skip
        out: list[State] = []
        for s in ((data.get("team") or {}).get("states") or {}).get("nodes") or []:
            name = str(s.get("name") or "")
            category = kinds.get(str(s.get("type") or ""), "other")
            if category == "in_progress" and _category(name) == "in_review":
                category = "in_review"
            out.append(State(str(s["id"]), name, category))
        return out

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        out: list[Item] = []
        after: str | None = None
        while len(out) < limit:
            data = await self.http.graphql(self.ISSUES, {"team": resource_id, "after": after})
            page = data.get("issues") or {}
            for issue in page.get("nodes") or []:
                description = str(issue.get("description") or "")
                out.append(
                    Item(
                        external_id=str(issue["id"]),
                        key=str(issue.get("identifier") or issue["id"]),
                        url=issue.get("url"),
                        item_type="issue",
                        title=_title(issue.get("title")),
                        description=_description(description),
                        criteria=criteria(description),
                        status=(issue.get("state") or {}).get("name"),
                        parent_external_id=(issue.get("parent") or {}).get("id"),
                        revision=issue.get("updatedAt"),
                    )
                )
            info = page.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                break
            after = info.get("endCursor")
        return out[:limit]

    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None:
        data = await self.http.graphql(
            "mutation Move($id: String!, $state: String!) { "
            "issueUpdate(id: $id, input: {stateId: $state}) { success } }",
            {"id": item.external_id, "state": state.id},
        )
        if not (data.get("issueUpdate") or {}).get("success"):
            raise ProviderError(f"Linear did not move {item.key} to {state.name}")

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        data = await self.http.graphql(
            "mutation Create($team: String!, $title: String!, $body: String!) { "
            "issueCreate(input: {teamId: $team, title: $title, description: $body}) { "
            "success issue { id identifier url updatedAt state { name } } } }",
            {"team": resource_id, "title": _title(story.title), "body": story.markdown()},
        )
        made = (data.get("issueCreate") or {}).get("issue") or {}
        if not made.get("id"):
            raise ProviderError("Linear did not create the issue")
        return _created(story, str(made["id"]), str(made.get("identifier") or made["id"]),
                        made.get("url"), "issue", (made.get("state") or {}).get("name"),
                        made.get("updatedAt"))  # fmt: skip

    async def register_webhook(self, resource: Resource, url: str) -> str:
        data = await self.http.graphql(
            "mutation Hook($url: String!, $team: String!) { webhookCreate(input: {url: $url, "
            'teamId: $team, resourceTypes: ["Issue"], label: "AI Factory"}) { '
            "success webhook { id } } }",
            {"url": url, "team": resource.id},
        )
        made = (data.get("webhookCreate") or {}).get("webhook") or {}
        if not made.get("id"):
            raise ProviderError("Linear did not create the webhook (a workspace admin's key can)")
        return str(made["id"])

    async def unregister_webhook(self, resource: Resource, remote_id: str) -> None:
        await self.http.graphql(
            "mutation Unhook($id: String!) { webhookDelete(id: $id) { success } }",
            {"id": remote_id},
        )

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        data = await self.http.graphql(
            "mutation Comment($id: String!, $body: String!) { "
            "commentCreate(input: {issueId: $id, body: $body}) { success } }",
            {"id": item.external_id, "body": f"{text} [{link}]({link})"},
        )
        if not (data.get("commentCreate") or {}).get("success"):
            raise ProviderError(f"Linear did not take the comment on {item.key}")


# --- Trello ----------------------------------------------------------------------------------

_TRELLO_ID = re.compile(r"^[0-9a-fA-F]{24}$")


def _trello_id(value: str, what: str) -> str:
    if not _TRELLO_ID.fullmatch(value):
        raise ProviderError(f"the {what} {value[:40]!r} is not a Trello id")
    return value


class Trello:
    provider = "trello"

    def __init__(self, credential: Credential, http: Http) -> None:
        self.http = http

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        key = (credential.username or "").replace('"', "")
        token = credential.token.replace('"', "")
        return {"Authorization": f'OAuth oauth_consumer_key="{key}", oauth_token="{token}"'}

    async def account(self) -> Account:
        me = await self.http.call(
            "GET", "members/me", params={"fields": "id,fullName,username"}
        ) or {}  # fmt: skip
        return Account(str(me.get("id") or ""), str(me.get("fullName") or me.get("username")))

    async def resources(self) -> list[Resource]:
        boards = await self.http.call(
            "GET", "members/me/boards", params={"filter": "open", "fields": "id,name"}
        ) or []  # fmt: skip
        return [Resource(str(b["id"]), str(b.get("name") or b["id"]), None, "board")
                for b in boards[:MAX_RESOURCES] if b.get("id")]  # fmt: skip

    async def states(self, resource_id: str) -> list[State]:
        lists = await self.http.call(
            "GET", f"boards/{_trello_id(resource_id, 'board')}/lists",
            params={"filter": "open", "fields": "id,name"},
        ) or []  # fmt: skip
        return [State(str(x["id"]), str(x.get("name") or ""), _category(str(x.get("name") or "")))
                for x in lists if x.get("id")]  # fmt: skip

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        board = _trello_id(resource_id, "board")
        names = {s.id: s.name for s in await self.states(board)}
        cards = await self.http.call(
            "GET", f"boards/{board}/cards",
            params={"fields": "id,idShort,name,desc,idList,shortUrl,dateLastActivity",
                    "checklists": "all"},
        ) or []  # fmt: skip
        out: list[Item] = []
        for card in cards[:limit]:
            description = str(card.get("desc") or "")
            listed = [
                str(check.get("name") or "")
                for checklist in card.get("checklists") or []
                if re.search(r"accept|criteri|definition of done", str(checklist.get("name") or ""),
                             re.IGNORECASE)
                for check in checklist.get("checkItems") or []
            ]  # fmt: skip
            out.append(
                Item(
                    external_id=str(card["id"]),
                    key=f"#{card.get('idShort') or card['id'][:8]}",
                    url=card.get("shortUrl"),
                    item_type="card",
                    title=_title(card.get("name")),
                    description=_description(description),
                    criteria=unique_criteria(listed) or criteria(description),
                    status=names.get(str(card.get("idList") or "")),
                    parent_external_id=None,
                    revision=card.get("dateLastActivity"),
                )
            )
        return out

    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None:
        await self.http.call(
            "PUT", f"cards/{_trello_id(item.external_id, 'card')}",
            json_body={"idList": _trello_id(state.id, "list")},
        )  # fmt: skip

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        board = _trello_id(resource_id, "board")
        target = planned
        if target is None:
            lists = await self.states(board)
            target = lists[0] if lists else None
        if target is None:
            raise ProviderError("the Trello board has no list to add the card to")
        description = "\n\n".join(
            [x for x in (story.description.strip(), f"Written in AI Factory ({story.key}).") if x]
        )
        card = await self.http.call(
            "POST", "cards",
            json_body={"idList": _trello_id(target.id, "list"), "name": _title(story.title),
                       "desc": description},
        ) or {}  # fmt: skip
        card_id = _trello_id(str(card.get("id") or ""), "card")
        if story.criteria:
            checklist = await self.http.call(
                "POST", "checklists", json_body={"idCard": card_id, "name": "Acceptance criteria"}
            ) or {}  # fmt: skip
            checklist_id = _trello_id(str(checklist.get("id") or ""), "checklist")
            for criterion in story.criteria:
                await self.http.call(
                    "POST", f"checklists/{checklist_id}/checkItems", json_body={"name": criterion}
                )
        return _created(story, card_id, f"#{card.get('idShort') or card_id[:8]}",
                        card.get("shortUrl"), "card", target.name,
                        card.get("dateLastActivity"))  # fmt: skip

    async def register_webhook(self, resource: Resource, url: str) -> str:
        made = await self.http.call(
            "POST", "webhooks",
            json_body={"callbackURL": url, "idModel": _trello_id(resource.id, "board"),
                       "description": "AI Factory"},
        ) or {}  # fmt: skip
        return _trello_id(str(made.get("id") or ""), "webhook")

    async def unregister_webhook(self, resource: Resource, remote_id: str) -> None:
        await self.http.call("DELETE", f"webhooks/{_trello_id(remote_id, 'webhook')}")

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        await self.http.call(
            "POST", f"cards/{_trello_id(item.external_id, 'card')}/actions/comments",
            json_body={"text": f"{text} {link}"},
        )  # fmt: skip


# --- GitHub Projects v2 ----------------------------------------------------------------------


class GitHubProjects:
    provider = "github_projects"
    PROJECTS = "nodes { id number title }"
    ITEMS = """
      query Items($id: ID!, $after: String) {
        node(id: $id) { ... on ProjectV2 {
          items(first: 100, after: $after) {
            nodes {
              id updatedAt
              status: fieldValueByName(name: "Status") {
                ... on ProjectV2ItemFieldSingleSelectValue { name optionId }
              }
              content {
                __typename
                ... on Issue { id number title body url repository { nameWithOwner } }
                ... on DraftIssue { id title body }
              }
            }
            pageInfo { hasNextPage endCursor }
          }
        } }
      }"""

    def __init__(self, credential: Credential, http: Http) -> None:
        self.http = http
        self.app_owner = credential.app_owner
        self.app_owner_kind = credential.app_owner_kind or "Organization"
        # Webhooks are REST, beside the GraphQL API.
        self.rest = Http(
            "https://api.github.com", self.headers(credential), transport=http.transport,
            resolver=http.resolver,
        )  # fmt: skip

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        return {"Authorization": f"Bearer {credential.token}"}

    @staticmethod
    def _owner(resource: Resource) -> str:
        owner = resource.name.split(":", 1)[0].strip()
        if not owner or ":" not in resource.name:
            raise ProviderError("the project's owner is not known")
        return _safe(owner, "owner")

    async def register_webhook(self, resource: Resource, url: str) -> str:
        owner = self._owner(resource)
        try:
            made = await self.rest.call(
                "POST", f"orgs/{quote(owner)}/hooks",
                json_body={"name": "web", "active": True, "events": ["projects_v2_item"],
                           "config": {"url": url, "content_type": "json"}},
            ) or {}  # fmt: skip
        except ProviderError as exc:
            if exc.status == 404:
                raise ProviderError(
                    "GitHub sends project events for organization projects only, and the token "
                    "needs the admin:org_hook scope"
                ) from None
            raise
        if not made.get("id"):
            raise ProviderError("GitHub did not create the webhook")
        return f"{owner}/{made['id']}"

    async def unregister_webhook(self, resource: Resource, remote_id: str) -> None:
        owner, _, hook = remote_id.partition("/")
        await self.rest.call(
            "DELETE", f"orgs/{quote(_safe(owner, 'owner'))}/hooks/{quote(_safe(hook, 'hook'))}"
        )

    def _owner_query(self) -> str:
        return "organization" if self.app_owner_kind == "Organization" else "user"

    async def account(self) -> Account:
        if self.app_owner:
            # An installation token has no person behind it: the installation's owner.
            data = await self.http.graphql(
                f"query Owner($login: String!) {{ {self._owner_query()}(login: $login) "
                "{ id login } }",
                {"login": self.app_owner},
            )
            owner = data.get(self._owner_query()) or {}
            return Account(str(owner.get("id") or ""), f"{owner.get('login')} (GitHub App)")
        data = await self.http.graphql("query { viewer { id login name } }")
        viewer = data.get("viewer") or {}
        return Account(str(viewer.get("id") or ""), str(viewer.get("login") or viewer.get("name")))

    async def resources(self) -> list[Resource]:
        if self.app_owner:
            data = await self.http.graphql(
                f"query Projects($login: String!) {{ {self._owner_query()}(login: $login) "
                "{ login projectsV2(first: 100) { " + self.PROJECTS + " } } }",
                {"login": self.app_owner},
            )
            owner = data.get(self._owner_query()) or {}
            return [
                Resource(str(p["id"]), f"{owner.get('login')}: {p.get('title')}",
                         f"#{p.get('number')}")
                for p in (owner.get("projectsV2") or {}).get("nodes") or []
                if isinstance(p, dict) and p.get("id")
            ][:MAX_RESOURCES]  # fmt: skip
        data = await self.http.graphql(
            "query { viewer { login projectsV2(first: 50) { " + self.PROJECTS + " } "
            "organizations(first: 20) { nodes { login projectsV2(first: 50) { "
            + self.PROJECTS
            + " } } } } }"
        )
        viewer = data.get("viewer") or {}
        owners = [(viewer.get("login"), viewer.get("projectsV2"))] + [
            (o.get("login"), o.get("projectsV2"))
            for o in (viewer.get("organizations") or {}).get("nodes") or []
            if isinstance(o, dict)
        ]
        out: list[Resource] = []
        for owner, projects in owners:
            for p in (projects or {}).get("nodes") or []:
                if isinstance(p, dict) and p.get("id"):
                    out.append(Resource(str(p["id"]), f"{owner}: {p.get('title')}",
                                        f"#{p.get('number')}"))  # fmt: skip
        return out[:MAX_RESOURCES]

    async def states(self, resource_id: str) -> list[State]:
        data = await self.http.graphql(
            "query Status($id: ID!) { node(id: $id) { ... on ProjectV2 { "
            'field(name: "Status") { ... on ProjectV2SingleSelectField { id options { id name } } }'
            " } } }",
            {"id": resource_id},
        )
        status = (data.get("node") or {}).get("field") or {}
        return [
            State(str(o["id"]), str(o.get("name") or ""), _category(str(o.get("name") or "")),
                  {"field_id": status.get("id")})
            for o in status.get("options") or [] if o.get("id")
        ]  # fmt: skip

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        out: list[Item] = []
        after: str | None = None
        while len(out) < limit:
            data = await self.http.graphql(self.ITEMS, {"id": resource_id, "after": after})
            page = (data.get("node") or {}).get("items") or {}
            for node in page.get("nodes") or []:
                content = node.get("content") or {}
                kind = content.get("__typename")
                if kind not in {"Issue", "DraftIssue"}:
                    continue  # pull requests are not work to plan
                body = str(content.get("body") or "")
                issue = kind == "Issue"
                repo = (content.get("repository") or {}).get("nameWithOwner")
                out.append(
                    Item(
                        external_id=str(node["id"]),
                        key=f"{repo}#{content.get('number')}" if issue else "draft",
                        url=content.get("url"),
                        item_type="issue" if issue else "item",
                        title=_title(content.get("title")),
                        description=_description(body),
                        criteria=criteria(body),
                        status=(node.get("status") or {}).get("name"),
                        parent_external_id=None,
                        revision=node.get("updatedAt"),
                        extra={"content_id": content.get("id") if issue else None},
                    )
                )
            info = page.get("pageInfo") or {}
            if not info.get("hasNextPage"):
                break
            after = info.get("endCursor")
        return out[:limit]

    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None:
        field_id = state.extra.get("field_id")
        if not field_id:
            raise ProviderError("the project has no Status field to move items with")
        await self.http.graphql(
            "mutation Move($project: ID!, $item: ID!, $field: ID!, $option: String!) { "
            "updateProjectV2ItemFieldValue(input: {projectId: $project, itemId: $item, "
            "fieldId: $field, value: {singleSelectOptionId: $option}}) { projectV2Item { id } } }",
            {"project": resource_id, "item": item.external_id, "field": field_id,
             "option": state.id},
        )  # fmt: skip

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        data = await self.http.graphql(
            "mutation Create($project: ID!, $title: String!, $body: String!) { "
            "addProjectV2DraftIssue(input: {projectId: $project, title: $title, body: $body}) { "
            "projectItem { id updatedAt } } }",
            {"project": resource_id, "title": _title(story.title), "body": story.markdown()},
        )
        made = (data.get("addProjectV2DraftIssue") or {}).get("projectItem") or {}
        if not made.get("id"):
            raise ProviderError("GitHub did not add the draft item")
        item = _created(story, str(made["id"]), "draft", None, "item", None,
                        made.get("updatedAt"), {"content_id": None})  # fmt: skip
        if planned is not None:
            await self.transition(resource_id, ItemRef(item.external_id, item.key), planned)
            item = replace(item, status=planned.name)
        return item

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        subject = item.extra.get("content_id")
        if not subject:
            raise ProviderError("a draft item cannot take comments")
        await self.http.graphql(
            "mutation Comment($subject: ID!, $body: String!) { "
            "addComment(input: {subjectId: $subject, body: $body}) { clientMutationId } }",
            {"subject": subject, "body": f"{text} {link}"},
        )


# --- Figma (design references, not work items) ------------------------------------------------


class Figma:
    """A Figma sign-in: checked by its account; it reaches files, not boards, so it lists no
    resources and is never bound (:data:`NOT_BINDABLE`)."""

    provider = "figma"

    def __init__(self, credential: Credential, http: Http) -> None:
        self.http = http

    @staticmethod
    def headers(credential: Credential) -> dict[str, str]:
        return _bearer(credential)

    async def account(self) -> Account:
        me = await self.http.call("GET", "/v1/me")
        me = me if isinstance(me, dict) else {}
        return Account(str(me.get("id") or ""), str(me.get("handle") or me.get("email") or ""))

    async def resources(self) -> list[Resource]:
        return []

    def _not_bindable(self) -> ProviderError:
        return ProviderError("Figma is connected for design references, not work items")

    async def states(self, resource_id: str) -> list[State]:
        raise self._not_bindable()

    async def items(self, resource_id: str, limit: int = MAX_ITEMS) -> list[Item]:
        raise self._not_bindable()

    async def transition(self, resource_id: str, item: ItemRef, state: State) -> None:
        raise self._not_bindable()

    async def comment(self, resource_id: str, item: ItemRef, text: str, link: str) -> None:
        raise self._not_bindable()

    async def create(self, resource_id: str, story: Story, planned: State | None) -> Item:
        raise self._not_bindable()

    async def register_webhook(self, resource: Resource, url: str) -> str:
        raise self._not_bindable()

    async def unregister_webhook(self, resource: Resource, hook_id: str) -> None:
        raise self._not_bindable()


CLIENTS: dict[str, Any] = {
    "jira": Jira,
    "jira_dc": JiraDataCenter,
    "azure_devops": AzureDevOps,
    "linear": Linear,
    "trello": Trello,
    "github_projects": GitHubProjects,
    "figma": Figma,
}


def client_for(
    credential: Credential,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
    allow_private: bool = False,
) -> Client:
    kind = CLIENTS[credential.provider]
    base = credential.api_base or normalize_base_url(
        credential.provider, credential.base_url, allow_http=allow_private
    )
    http = Http(
        base, kind.headers(credential), transport=transport, resolver=resolver,
        allow_private=allow_private,
    )  # fmt: skip
    client: Client = kind(credential, http)
    return client

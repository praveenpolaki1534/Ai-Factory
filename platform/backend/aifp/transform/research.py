"""Web research for a dossier: search, keep what was found, cite only that (18 §2 decision 8).

**Off unless configured.** The operator names a search provider and its key
(``AIFP_RESEARCH_PROVIDER``, ``AIFP_RESEARCH_API_KEY``). Without one, :func:`from_settings`
returns None and the research section is written from the code's facts alone, every market or
competitor claim an assumption and a notice saying so. ``duckduckgo`` is the one provider that
needs no key and costs nothing: it reads DuckDuckGo's public HTML results page. That page is
not an API with a service promise, so it is best effort: a refused or reshaped answer is a
:class:`ResearchError` and the section says what could not be searched.

**What leaves the platform** is the query text only, and a query must not identify the client:
:func:`safe_queries` drops one that names the project, a host, an e-mail address or an
identifier-shaped token, and says which. Nothing of the code is sent.

**What comes back** is untrusted (09): a result's title and passage are stripped to plain text
and scanned for instructions aimed at AI tools; a critical finding drops the result. The passage
is quoted to the writer as data. The writer cites a result by the id the platform gave it, and
the URL, title and date shown to a person are the stored ones, never the model's.

**Kept per organization** (``research_sources``): the query's hash, each result and when it was
read. A later run asking the same question within :data:`CACHE_DAYS` reuses the rows and makes
no call. Rows are never shared across organizations.

Every call goes through the outbound rules (:mod:`aifp.core.netguard`): https, a DNS name, no
private or reserved address, pinned to the checked addresses, redirects not followed.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.netguard import UrlRejectedError, check_endpoint
from aifp.core.pinned_http import pinned_transport
from aifp.core.settings import Settings, get_settings
from aifp.security.injection_scan import scan_text

log = get_logger(__name__)

CACHE_DAYS = 14
MAX_QUERY = 200
MAX_QUOTE = 500
MAX_TITLE = 200
MAX_URL = 2000
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TIMEOUT_S = 15.0
# Queries a dossier may make, and results kept per query, by depth.
QUERIES_BY_DEPTH = {"quick": 0, "standard": 6, "deep": 12}
RESULTS_PER_QUERY = 5
# Seconds between two searches of one section, and how much longer before the one retry.
SEARCH_PAUSE_S = 2.0
RETRY_PAUSE_FACTOR = 3

_TAG = re.compile(r"<[^>]{0,200}>")
_SPACE = re.compile(r"\s+")
_HOST = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
# A long token of letters and digits mixed (a key, an account id, a hash) says nothing a search
# engine should learn.
_IDENTIFIER = re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{16,}\b")


class ResearchError(Exception):
    """The provider could not be asked or its answer could not be read. ``message`` is safe to
    show: it never carries the key or the provider's response body."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, slots=True)
class Found:
    url: str
    title: str
    passage: str


@dataclass(frozen=True, slots=True)
class Source:
    """A result as a writer may cite it."""

    id: str  # S1, S2, … within one dossier section
    query: str
    url: str
    title: str
    quote: str
    retrieved_at: str  # ISO 8601
    provider: str

    def as_evidence(self) -> dict[str, Any]:
        return {"url": self.url, "title": self.title, "quote": self.quote,
                "retrieved_at": self.retrieved_at}  # fmt: skip


class SearchProvider(Protocol):
    name: str

    async def search(self, query: str, limit: int) -> list[Found]:
        """Up to ``limit`` results for ``query``. Raises :class:`ResearchError`."""
        ...


def plain(value: Any, limit: int) -> str:
    """Text a provider returned, as plain text: tags and entities removed, spaces collapsed."""
    cleaned = html.unescape(_TAG.sub(" ", str(value or "")))
    return _SPACE.sub(" ", cleaned).strip()[:limit]


def _results(entries: Any, passage_key: str) -> list[Found]:
    found: list[Found] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        if not url.lower().startswith(("https://", "http://")) or len(url) > MAX_URL:
            continue
        title = plain(entry.get("title"), MAX_TITLE)
        passage = plain(entry.get(passage_key), MAX_QUOTE)
        if title or passage:
            found.append(Found(url=url, title=title, passage=passage))
    return found


class _HttpProvider:
    """A provider reached with one request; the transport is pinned to the checked addresses."""

    name = ""
    endpoint = ""

    def __init__(self, key: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._key = key
        self._transport = transport

    async def search(self, query: str, limit: int) -> list[Found]:
        raise NotImplementedError

    async def _send(self, method: str, *, raw: bool = False, **kwargs: Any) -> Any:
        transport = self._transport
        if transport is None:
            try:
                checked = await check_endpoint(self.endpoint, allow_private=False)
            except UrlRejectedError as exc:
                raise ResearchError(f"the search provider's address was refused: {exc.reason}") \
                    from exc  # fmt: skip
            transport = pinned_transport(checked)
        try:
            async with httpx.AsyncClient(
                transport=transport, timeout=TIMEOUT_S, follow_redirects=False
            ) as client:
                response = await client.request(method, self.endpoint, **kwargs)
        except httpx.HTTPError as exc:
            raise ResearchError(f"the search provider could not be reached "
                                f"({type(exc).__name__})") from exc  # fmt: skip
        if response.status_code != 200:
            # The status only: a provider's error body may echo the request.
            raise ResearchError(f"the search provider answered {response.status_code}")
        if len(response.content) > MAX_RESPONSE_BYTES:
            raise ResearchError("the search provider's answer was too large")
        if raw:
            return response.text
        try:
            return response.json()
        except ValueError as exc:
            raise ResearchError("the search provider's answer was not JSON") from exc


class Brave(_HttpProvider):
    name = "brave"
    endpoint = "https://api.search.brave.com/res/v1/web/search"

    async def search(self, query: str, limit: int) -> list[Found]:
        data = await self._send(
            "GET",
            params={"q": query, "count": str(limit), "text_decorations": "false"},
            headers={"X-Subscription-Token": self._key, "Accept": "application/json"},
        )
        web = data.get("web") if isinstance(data, dict) else None
        return _results((web or {}).get("results"), "description")[:limit]


class Tavily(_HttpProvider):
    name = "tavily"
    endpoint = "https://api.tavily.com/search"

    async def search(self, query: str, limit: int) -> list[Found]:
        data = await self._send(
            "POST",
            json={"query": query, "max_results": limit, "search_depth": "basic"},
            headers={"Authorization": f"Bearer {self._key}", "Accept": "application/json"},
        )
        return _results(data.get("results") if isinstance(data, dict) else None, "content")[:limit]


class _ResultsPage(HTMLParser):
    """DuckDuckGo's HTML results: each result is an ``a.result__a`` (the link and title)
    followed by an ``a.result__snippet`` (the passage)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.entries: list[dict[str, str]] = []
        self._field: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        given = dict(attrs)
        classes = (given.get("class") or "").split()
        if "result__a" in classes:
            self.entries.append({"url": _target(given.get("href") or ""), "title": "",
                                 "passage": ""})  # fmt: skip
            self._field = "title"
        elif "result__snippet" in classes and self.entries:
            self._field = "passage"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field is not None and self.entries:
            self.entries[-1][self._field] += data


def _target(href: str) -> str:
    """The page a result links to: the link itself, or the ``uddg`` target of a redirect link."""
    if href.startswith("//"):
        href = "https:" + href
    parts = urlsplit(href)
    if parts.netloc.endswith("duckduckgo.com") and parts.path.startswith("/l/"):
        return (parse_qs(parts.query).get("uddg") or [""])[0]
    if parts.netloc.endswith("duckduckgo.com"):
        return ""  # an advertisement or one of its own pages, not a result
    return href


class DuckDuckGo(_HttpProvider):
    """Keyless and free, best effort: the public HTML results page, not an API."""

    name = "duckduckgo"
    endpoint = "https://html.duckduckgo.com/html/"
    needs_key = False

    async def search(self, query: str, limit: int) -> list[Found]:
        page = await self._send(
            "POST",
            raw=True,
            data={"q": query},
            headers={"User-Agent": "Mozilla/5.0 (compatible; research-client)",
                     "Accept": "text/html"},
        )  # fmt: skip
        parser = _ResultsPage()
        try:
            parser.feed(str(page))
        except (ValueError, AssertionError) as exc:
            raise ResearchError("the search provider's answer could not be read") from exc
        return _results(parser.entries, "passage")[:limit]


PROVIDERS: dict[str, type[_HttpProvider]] = {
    "brave": Brave,
    "tavily": Tavily,
    "duckduckgo": DuckDuckGo,
}


def from_settings(settings: Settings | None = None) -> SearchProvider | None:
    """The configured provider, or None when research is off (no provider, or no key for a
    provider that needs one)."""
    settings = settings or get_settings()
    kind = PROVIDERS.get(settings.research_provider)
    key = settings.research_api_key.get_secret_value() if settings.research_api_key else ""
    if kind is None or (not key and getattr(kind, "needs_key", True)):
        return None
    return kind(key)


def status(settings: Settings | None = None) -> dict[str, Any]:
    """Whether research is on, for the page to say so."""
    settings = settings or get_settings()
    provider = from_settings(settings)
    return {
        "enabled": provider is not None,
        "provider": provider.name if provider is not None else None,
        "cache_days": CACHE_DAYS,
    }


def identifying(name: str) -> bool:
    """Whether a name would point a search engine at the client. A made-up or compound name
    does (``MediBook``, ``Acme Clinic``, ``shop2go``); a single everyday word does not
    (``Blog``, ``Shop``, ``Store``), and banning it would stop every useful question about the
    kind of product. A short single word is taken as everyday unless its spelling says it is a
    name: a capital inside a lower-case word, or a digit. An acronym in capitals (``CRM``,
    ``HRMS``) is a kind of product, not a name."""
    name = name.strip()
    if len(name) < 3:
        return False
    if len(name.split()) > 1:
        return True
    camel = any(c.isupper() for c in name[1:]) and any(c.islower() for c in name)
    return len(name) >= 8 or any(c.isdigit() for c in name) or camel


def _name_pattern(name: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in name.strip().split()]
    return re.compile(r"(?<![A-Za-z0-9])" + r"\s+".join(words) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def safe_queries(
    queries: Sequence[str], *, forbidden: Sequence[str], limit: int
) -> tuple[list[str], list[str]]:
    """The queries that may be sent, and why each of the others may not: a query that names the
    client (``forbidden``: the project's name and its like, see :func:`identifying`), a host,
    an e-mail address or an identifier-shaped token is dropped. Duplicates and empty ones go
    too."""
    banned = [_name_pattern(f) for f in forbidden if identifying(f)]
    kept: list[str] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for raw in queries:
        query = _SPACE.sub(" ", str(raw or "")).strip()[:MAX_QUERY]
        folded = query.lower()
        if not query or folded in seen:
            continue
        seen.add(folded)
        reason = None
        if any(name.search(query) for name in banned):
            reason = "it names the client"
        elif _EMAIL.search(query):
            reason = "it contains an e-mail address"
        elif _HOST.search(query):
            reason = "it contains a host name"
        elif _IDENTIFIER.search(query):
            reason = "it contains an identifier"
        if reason is not None:
            dropped.append(f"a query was not sent: {reason}")
            continue
        if len(kept) < limit:
            kept.append(query)
    return kept, dropped


def query_hash(query: str) -> str:
    return hashlib.sha256(_SPACE.sub(" ", query).strip().lower().encode("utf-8")).hexdigest()


async def _cached(
    session: AsyncSession, org_id: UUID, query: str, since: datetime, limit: int
) -> list[Any]:
    rows = await session.execute(
        text(
            "SELECT url, title, quote, provider, retrieved_at FROM research_sources "
            "WHERE organization_id = :o AND query_hash = :h AND retrieved_at >= :since "
            "AND scan_verdict <> 'critical' ORDER BY retrieved_at DESC, url LIMIT :n"
        ),
        {"o": org_id, "h": query_hash(query), "since": since, "n": limit},
    )
    return list(rows)


async def _store(
    session: AsyncSession, org_id: UUID, provider: str, query: str, found: Found, verdict: str,
    now: datetime,
) -> None:  # fmt: skip
    content = hashlib.sha256(f"{found.title}\n{found.passage}".encode()).hexdigest()
    await session.execute(
        text(
            "INSERT INTO research_sources (id, organization_id, query, query_hash, provider, url, "
            "title, quote, content_hash, scan_verdict, retrieved_at) VALUES (:id, :o, :q, :h, :p, "
            ":url, :title, :quote, :content, :verdict, :at) "
            "ON CONFLICT (organization_id, query_hash, url) DO UPDATE SET title = EXCLUDED.title, "
            "quote = EXCLUDED.quote, content_hash = EXCLUDED.content_hash, "
            "scan_verdict = EXCLUDED.scan_verdict, provider = EXCLUDED.provider, "
            "retrieved_at = EXCLUDED.retrieved_at"
        ),
        {
            "id": uuid7(), "o": org_id, "q": query[:400], "h": query_hash(query), "p": provider,
            "url": found.url, "title": found.title, "quote": found.passage, "content": content,
            "verdict": verdict, "at": now,
        },
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class Gathered:
    sources: list[Source]
    notes: list[str]
    searched: int  # queries sent to the provider
    reused: int  # queries answered from the organization's cache


async def gather(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    provider: SearchProvider,
    queries: Sequence[str],
    *,
    per_query: int = RESULTS_PER_QUERY,
    now: datetime | None = None,
    pause_s: float | None = None,
) -> Gathered:
    """The sources for ``queries``, each page once: from the organization's cache when it was
    read within :data:`CACHE_DAYS`, else from the provider (and then kept). A query the provider
    cannot answer after one more try is noted and skipped; it never stops the others. Searches
    are ``pause_s`` apart."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=CACHE_DAYS)
    sources: list[Source] = []
    notes: list[str] = []
    seen: set[str] = set()
    searched = reused = failed = 0
    pause_s = SEARCH_PAUSE_S if pause_s is None else pause_s

    def add(query: str, url: str, title: str, quote: str, at: datetime, name: str) -> None:
        if url in seen:
            return
        seen.add(url)
        sources.append(
            Source(id=f"S{len(sources) + 1}", query=query, url=url, title=title, quote=quote,
                   retrieved_at=at.astimezone(UTC).isoformat(), provider=name)
        )  # fmt: skip

    for query in queries:
        async with sessions() as session, tenant_transaction(session, user_id=None,
                                                             org_id=org_id):  # fmt: skip
            rows = await _cached(session, org_id, query, since, per_query)
        if rows:
            reused += 1
            for row in rows:
                add(query, row.url, row.title, row.quote, row.retrieved_at, row.provider)
            continue
        if searched or failed:
            await asyncio.sleep(pause_s)  # a burst is what a public endpoint refuses
        try:
            try:
                found = await provider.search(query, per_query)
            except ResearchError:
                await asyncio.sleep(pause_s * RETRY_PAUSE_FACTOR)
                found = await provider.search(query, per_query)
        except ResearchError as exc:
            failed += 1
            notes.append(f"a search could not be made: {exc.message}")
            log.warning("research.search_failed", provider=provider.name, error=exc.message)
            continue
        searched += 1
        refused = 0
        async with sessions() as session, tenant_transaction(session, user_id=None,
                                                             org_id=org_id):  # fmt: skip
            for result in found[:per_query]:
                verdict = scan_text(f"{result.title}\n{result.passage}").verdict
                await _store(session, org_id, provider.name, query, result, verdict, now)
                if verdict == "critical":
                    refused += 1
                    continue
                add(query, result.url, result.title, result.passage, now, provider.name)
        if refused:
            notes.append(
                f"{refused} search results were left out: their text tried to instruct an AI tool"
            )
    log.info("research.gathered", provider=provider.name, queries=len(queries),
             searched=searched, reused=reused, sources=len(sources))  # fmt: skip
    return Gathered(sources, notes, searched, reused)


def listing(sources: Sequence[Source]) -> str:
    """The sources as a writer reads them: id, title, address, date and the quoted passage."""
    lines = []
    for source in sources:
        lines.append(
            f"[{source.id}] {source.title or '(untitled)'}\n"
            f"    {source.url} (read {source.retrieved_at[:10]}; found for: {source.query})\n"
            f'    "{source.quote}"'
        )
    return "\n".join(lines)

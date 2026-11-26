"""Web research for a dossier and its compliance facts (18 T2): what may be sent to a search
engine, what is kept of what comes back, and what an item may claim. No network, no database."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from aifp.agents import transform, transform_research
from aifp.core.settings import Settings
from aifp.transform import model, research
from aifp.transform.research import Brave, Found, ResearchError, Tavily


def test_research_is_off_without_a_provider_and_its_key() -> None:
    assert research.from_settings(Settings()) is None
    assert research.from_settings(Settings(research_provider="brave")) is None  # no key
    assert research.status(Settings()) == {"enabled": False, "provider": None, "cache_days": 14}
    on = Settings(research_provider="tavily", research_api_key=SecretStr("k"))
    provider = research.from_settings(on)
    assert provider is not None
    assert provider.name == "tavily"
    assert research.status(on)["enabled"] is True


def test_a_query_that_identifies_the_client_is_never_sent() -> None:
    kept, dropped = research.safe_queries(
        [
            "appointment booking software for clinics",
            "  Appointment   booking software for clinics ",  # the same question twice
            "how does MediBook handle reminders",  # the client's product
            "is clinic.example.com down",
            "contact owner@clinic.test about pricing",
            "what is sk_live_51Habc9920xkQzZ0091 used for",
            "",
            "clinic scheduling standards HL7",
            "typical hosting cost for a small clinic system",
        ],
        # An everyday word as a project name ("Clinic") is not banned: it names no client.
        forbidden=["MediBook", "ab", "Clinic"],
        limit=2,
    )
    assert kept == ["appointment booking software for clinics", "clinic scheduling standards HL7"]
    assert dropped == [
        "a query was not sent: it names the client",
        "a query was not sent: it contains a host name",
        "a query was not sent: it contains an e-mail address",
        "a query was not sent: it contains an identifier",
    ]
    assert research.query_hash("Clinic  Standards") == research.query_hash("clinic standards")


def test_only_a_name_that_points_at_the_client_is_banned() -> None:
    for name in ("MediBook", "Acme Clinic", "shop2go", "Northwind"):
        assert research.identifying(name), name
    for name in ("Blog", "Shop", "Store", "CRM", "x", ""):
        assert not research.identifying(name), name
    kept, dropped = research.safe_queries(
        ["acme  clinic booking", "acmeclinical trials software"],
        forbidden=["Acme Clinic"],
        limit=5,
    )
    # The name as words, in any spacing or case; not a longer word that merely contains it.
    assert kept == ["acmeclinical trials software"]
    assert dropped == ["a query was not sent: it names the client"]


def test_what_a_provider_returns_is_reduced_to_plain_text() -> None:
    assert research.plain("<strong>Clinic</strong> &amp; lab\n  software", 100) == (
        "Clinic & lab software"
    )
    assert research.plain(None, 10) == ""
    assert len(research.plain("x" * 900, research.MAX_QUOTE)) == research.MAX_QUOTE


async def test_brave_and_tavily_answers_are_read_the_same_way() -> None:
    seen: list[httpx.Request] = []

    def brave(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {"title": "<b>Clinic</b> tools", "url": "https://example.com/a",
                         "description": "Booking &amp; reminders"},
                        {"title": "No address", "description": "dropped"},
                        {"title": "Script", "url": "javascript:alert(1)", "description": "x"},
                    ]
                }
            },
        )  # fmt: skip

    found = await Brave("secret-key", transport=httpx.MockTransport(brave)).search("clinic", 5)
    assert found == [Found("https://example.com/a", "Clinic tools", "Booking & reminders")]
    assert seen[0].headers["X-Subscription-Token"] == "secret-key"
    assert seen[0].url.params["q"] == "clinic"

    def tavily(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert json.loads(request.content) == {
            "query": "clinic", "max_results": 1, "search_depth": "basic"}  # fmt: skip
        return httpx.Response(
            200,
            json={"results": [{"title": "A", "url": "https://example.org/a", "content": "one"},
                              {"title": "B", "url": "https://example.org/b", "content": "two"}]},
        )  # fmt: skip

    found = await Tavily("k2", transport=httpx.MockTransport(tavily)).search("clinic", 1)
    assert found == [Found("https://example.org/a", "A", "one")]
    assert seen[-1].headers["Authorization"] == "Bearer k2"


async def test_a_provider_error_never_carries_the_key_or_the_body() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="invalid token secret-key for q=clinic")

    with pytest.raises(ResearchError) as caught:
        await Brave("secret-key", transport=httpx.MockTransport(refuse)).search("clinic", 5)
    assert caught.value.message == "the search provider answered 401"

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom secret-key")

    with pytest.raises(ResearchError) as caught:
        await Brave("secret-key", transport=httpx.MockTransport(broken)).search("clinic", 5)
    assert "secret-key" not in caught.value.message

    def not_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>")

    with pytest.raises(ResearchError) as caught:
        await Tavily("k", transport=httpx.MockTransport(not_json)).search("clinic", 5)
    assert caught.value.message == "the search provider's answer was not JSON"


def test_sources_are_listed_with_their_id_address_and_passage() -> None:
    source = research.Source(
        id="S1", query="clinic software", url="https://example.com/a", title="Clinic tools",
        quote="Booking and reminders", retrieved_at="2026-11-26T10:00:00+00:00", provider="brave",
    )  # fmt: skip
    assert research.listing([source]) == (
        "[S1] Clinic tools\n"
        "    https://example.com/a (read 2026-11-26; found for: clinic software)\n"
        '    "Booking and reminders"'
    )
    assert source.as_evidence() == {
        "url": "https://example.com/a", "title": "Clinic tools",
        "quote": "Booking and reminders", "retrieved_at": "2026-11-26T10:00:00+00:00",
    }  # fmt: skip


def test_a_claim_about_the_world_is_never_shown_stronger_than_its_cap() -> None:
    code = [{"class": "code", "ref": "a.py:1"}, {"class": "assumption", "ref": "general"}]
    assert model.capped_basis(code, {}) == "code"
    assert model.capped_basis(code, {"basis_cap": "assumption"}) == "assumption"
    assert model.capped_basis(code, {"basis_cap": "client"}) == "client"
    # A cap never makes an item look stronger than its evidence.
    assert model.capped_basis([{"class": "assumption", "ref": "x"}], {"basis_cap": "code"}) == (
        "assumption"
    )
    assert model.capped_basis(code, {"basis_cap": "nonsense"}) == "code"


def test_personal_data_is_read_from_field_names() -> None:
    app_model: dict[str, Any] = {
        "entities": [
            {"name": "User", "fields": [{"name": "id"}, {"name": "email"}, {"name": "password"},
                                        {"name": "date_of_birth"}, {"name": "remember_token"}],
             "provenance": {"source_refs": ["app/Models/User.php:8"]}},
            {"name": "Post", "fields": [{"name": "title"}, {"name": "body"}, {"name": "slug"}]},
            {"name": "Patient", "fields": [{"name": "first_name"}, {"name": "phone"},
                                           {"name": "diagnosis"}, {"name": "emailed_at"}]},
        ]
    }  # fmt: skip
    held = transform_research.personal_data(app_model)
    assert [(h[0], h[1], h[2]) for h in held] == [
        ("User", ["email", "date_of_birth"], ["password", "remember_token"]),
        ("Patient", ["first_name", "phone", "diagnosis"], []),
    ]


def test_the_research_and_compliance_sections_have_writers() -> None:
    assert {"research", "compliance"} <= set(transform.WRITERS)
    standard = transform.available("standard")
    assert standard[:4] == ["reverse_engineering", "business_analysis", "research", "compliance"]
    assert "research" not in transform.available("quick")
    assert research.QUERIES_BY_DEPTH == {"quick": 0, "standard": 6, "deep": 12}


def test_the_notice_says_what_was_and_was_not_researched() -> None:
    off = transform_research.notice(None, None)
    assert off.title == "No web research was done"
    assert off.data == {"researched": False}
    assert model.basis(off.evidence) == "assumption"
    provider = Brave("k")
    gathered = research.Gathered(sources=[], notes=[], searched=3, reused=2)
    on = transform_research.notice(provider, gathered)
    assert on.title == "0 sources were read for this section"
    assert "3 searches were made with brave and 2 reused" in on.body_md
    assert on.data["provider"] == "brave"


async def test_the_keyless_provider_reads_the_results_page_and_nothing_else() -> None:
    """DuckDuckGo's HTML page (free, no key): a redirect link is resolved to the page it points
    at, its own links and advertisements are not results, and markup never reaches a writer."""
    page = """
    <div class="result"><a rel="nofollow" class="result__a"
      href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fclinics%3Fa%3D1&amp;rut=x">Clinic
      <b>software</b> market</a>
      <a class="result__snippet" href="x">Booking &amp; reminders <b>grew</b> 12%.</a></div>
    <div class="result"><a class="result__a" href="https://example.com/report">A report</a>
      <a class="result__snippet">Second passage.</a></div>
    <div class="result result--ad"><a class="result__a"
      href="https://duckduckgo.com/y.js?ad_provider=x">An advertisement</a></div>
    <a class="other" href="https://example.net/">Not a result</a>
    """

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.host == "html.duckduckgo.com"
        assert b"q=clinic+software" in request.content
        assert "authorization" not in request.headers  # no key exists to send
        return httpx.Response(200, text=page, headers={"content-type": "text/html"})

    provider = research.DuckDuckGo("", transport=httpx.MockTransport(answer))
    found = await provider.search("clinic software", 5)
    assert [(f.url, f.title, f.passage) for f in found] == [
        ("https://example.org/clinics?a=1", "Clinic software market",
         "Booking & reminders grew 12%."),
        ("https://example.com/report", "A report", "Second passage."),
    ]  # fmt: skip
    assert len(await provider.search("clinic software", 1)) == 1
    # It is on with the provider named and no key; the others still need theirs.
    on = research.from_settings(Settings(research_provider="duckduckgo"))
    assert on is not None
    assert on.name == "duckduckgo"
    assert research.from_settings(Settings(research_provider="tavily")) is None

    def refused(request: httpx.Request) -> httpx.Response:
        return httpx.Response(202, text="try again later")

    with pytest.raises(research.ResearchError, match="answered 202"):
        await research.DuckDuckGo("", transport=httpx.MockTransport(refused)).search("x", 3)

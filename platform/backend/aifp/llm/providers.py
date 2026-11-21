"""Provider instances for the gateway, built from sealed credentials (06 §11, 09 SC-14, ADR-013).

Runs in the worker, the only process holding the private key ring. For a candidate model it reads
the organization's credential for that provider as ``aifp_system``, always filtered by
organization. If the organization has none, it uses the platform's credential
(``organization_id IS NULL``). It unseals the key with the row-bound AAD, re-checks a custom base
URL (SC-29/SC-42), and builds the adapter.

Adapters are cached per credential version (id + ``rotated_at``), so connections are reused and a
rotation takes effect on the next call. A custom base URL is reached only at the addresses its
check returned (connect-time pinning, :mod:`aifp.core.pinned_http`), and is checked again every
``PIN_TTL_S``: the same addresses keep the adapter, new ones build an adapter pinned to them, and a
refused answer (a host that now resolves to a private address) takes the target out.

The plaintext key lives only inside the SDK client of that adapter; it is never logged or put in
an exception message. A credential marked ``invalid``, or no credential at all, raises
:class:`AuthError`: that target is skipped and the call moves along the fallback chain without
retrying.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.netguard import (
    CheckedUrl,
    Resolver,
    UrlRejectedError,
    check_endpoint,
    system_resolver,
)
from aifp.core.sealing import KeyRing, UnsealError, aad
from aifp.llm.adapters.anthropic import AnthropicProvider, pinned_client_factory
from aifp.llm.models import (
    CREDENTIAL_PURPOSE,
    CREDENTIAL_SEALED,
    CREDENTIALS_TABLE,
    ModelProvider,
    ProviderKind,
    provider_credentials,
)
from aifp.llm.provider import LLMProvider
from aifp.llm.router import Candidate
from aifp.llm.types import AuthError, ProviderUnavailable

if TYPE_CHECKING:
    import httpx2

PIN_TTL_S = 300.0  # a custom base URL is checked and pinned again this often
RETIRED_CLOSE_S = 900.0  # a replaced adapter is closed after this (calls time out at 600 s)
ADAPTERS = frozenset({ProviderKind.ANTHROPIC})  # OpenAI, Gemini, compatible: later P2 adapters


@dataclass
class _Models:
    """``model_config_id`` → provider model id, shared by every cached adapter."""

    ids: dict[str, str] = field(default_factory=dict)

    def provider_model_id(self, model_config_id: str) -> str:
        return self.ids[model_config_id]


@dataclass(frozen=True, slots=True)
class _Cached:
    adapter: LLMProvider
    checked: CheckedUrl | None  # the pinned addresses of a custom base URL
    at: float  # when the base URL was last checked (monotonic)


@dataclass
class CredentialProviders:
    system_sessions: async_sessionmaker[AsyncSession]
    keyring: KeyRing
    allow_private_urls: bool = False
    http_client_factory: Callable[[], httpx2.AsyncClient] | None = None
    resolver: Resolver = system_resolver
    clock: Callable[[], float] = time.monotonic
    _models: _Models = field(default_factory=_Models)
    _cache: dict[tuple[UUID, datetime | None, str | None], _Cached] = field(default_factory=dict)
    _retired: list[tuple[float, LLMProvider]] = field(default_factory=list)  # (when, adapter)

    async def provider(self, candidate: Candidate, organization_id: UUID) -> LLMProvider:
        if candidate.provider_key not in ADAPTERS or candidate.provider_id is None:
            msg = f"no adapter for provider kind {candidate.provider_key!r} yet"
            raise ProviderUnavailable(msg, provider=candidate.provider_key)
        self._models.ids[str(candidate.model_config_id)] = candidate.model_id
        row = await self._credential(candidate.provider_id, organization_id)
        if row is None or row.status == "invalid":
            msg = "No valid API key is configured for this provider"
            raise AuthError(msg, provider=candidate.provider_key, model=candidate.model_id)
        key = (row.id, row.rotated_at, row.base_url)
        cached = self._cache.get(key)
        now = self.clock()
        if cached is not None and (cached.checked is None or now - cached.at < PIN_TTL_S):
            return cached.adapter
        await self._close_retired(now)
        checked = await self._check(row, candidate, key)
        if cached is not None and checked is not None and checked == cached.checked:
            self._cache[key] = _Cached(cached.adapter, checked, now)  # the same answer: keep it
            return cached.adapter
        if cached is not None:  # the host now resolves elsewhere: a new pin
            self._retire(key, now)
        adapter = self._build(row, candidate, checked)
        self._cache[key] = _Cached(adapter, checked, now)
        return adapter

    def _retire(self, key: tuple[UUID, datetime | None, str | None], now: float) -> None:
        """Drop a cached adapter; calls in flight may still use it, so it is closed later."""
        stale = self._cache.pop(key, None)
        if stale is not None:
            self._retired.append((now, stale.adapter))

    async def _close_retired(self, now: float) -> None:
        keep: list[tuple[float, LLMProvider]] = []
        for since, adapter in self._retired:
            if now - since < RETIRED_CLOSE_S:
                keep.append((since, adapter))
                continue
            close = getattr(adapter, "aclose", None)
            if close is not None:
                await close()
        self._retired = keep

    async def _check(
        self, row: Any, candidate: Candidate, key: tuple[UUID, datetime | None, str | None]
    ) -> CheckedUrl | None:
        """A custom base URL checked again (SC-29/SC-42); None for the provider's own endpoint."""
        if row.base_url is None:
            return None
        try:
            return await check_endpoint(
                row.base_url,
                allow_private=row.is_internal_endpoint and self.allow_private_urls,
                resolver=self.resolver,
            )
        except UrlRejectedError as exc:
            self._retire(key, self.clock())
            raise ProviderUnavailable(exc.message, provider=candidate.provider_key) from exc

    def _build(self, row: Any, candidate: Candidate, checked: CheckedUrl | None) -> LLMProvider:
        try:
            api_key = self.keyring.unseal(
                ciphertext=row.ciphertext,
                nonce=row.nonce,
                wrapped_dek=row.wrapped_dek,
                kek_id=row.kek_id,
                associated_data=aad(
                    organization_id=row.organization_id,
                    table=CREDENTIALS_TABLE,
                    record_id=row.id,
                    purpose=CREDENTIAL_PURPOSE,
                ),
            )
        except UnsealError as exc:
            msg = "The provider credential could not be unsealed"
            raise AuthError(msg, provider=candidate.provider_key) from exc
        factory = self.http_client_factory
        if factory is None and checked is not None:
            factory = pinned_client_factory(checked)  # connect only to the checked addresses
        try:
            return AnthropicProvider(
                api_key=api_key,
                models=self._models,
                base_url=row.base_url,
                http_client_factory=factory,
            )
        finally:
            del api_key

    async def _credential(self, provider_id: UUID, organization_id: UUID) -> Any:
        creds = provider_credentials.c
        query = (
            select(
                creds.id,
                creds.organization_id,
                creds.status,
                creds.kek_id,
                creds.rotated_at,
                *CREDENTIAL_SEALED,
                ModelProvider.base_url,
                ModelProvider.is_internal_endpoint,
            )
            .join_from(provider_credentials, ModelProvider, ModelProvider.id == creds.provider_id)
            .where(
                creds.provider_id == provider_id,
                # aifp_system bypasses RLS: the organization filter is explicit and mandatory.
                or_(creds.organization_id == organization_id, creds.organization_id.is_(None)),
            )
            .order_by(creds.organization_id.is_(None))  # the organization's own key first
            .limit(1)
        )
        async with self.system_sessions() as session, session.begin():
            return (await session.execute(query)).one_or_none()

    async def aclose(self) -> None:
        for adapter in [c.adapter for c in self._cache.values()] + [a for _, a in self._retired]:
            close = getattr(adapter, "aclose", None)
            if close is not None:
                await close()
        self._cache.clear()
        self._retired.clear()

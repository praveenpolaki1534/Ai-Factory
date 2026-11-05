"""Provider instances for the gateway, built from sealed credentials (06 §11, 09 SC-14, ADR-013).

Runs in the worker, the only process holding the private key ring. For a candidate model it reads
the organization's credential for that provider as ``aifp_system``, always filtered by
organization. If the organization has none, it uses the platform's credential
(``organization_id IS NULL``). It unseals the key with the row-bound AAD, re-checks a custom base
URL (SC-29/SC-42), and builds the adapter.

Adapters are cached per credential version (id + ``rotated_at``), so connections are reused and a
rotation takes effect on the next call. The plaintext key lives only inside the SDK client of that
adapter; it is never logged or put in an exception message. A credential marked ``invalid``, or no
credential at all, raises :class:`AuthError`: that target is skipped and the call moves along the
fallback chain without retrying.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.netguard import UrlRejectedError, check_endpoint
from aifp.core.sealing import KeyRing, UnsealError, aad
from aifp.llm.adapters.anthropic import AnthropicProvider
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

ADAPTERS = frozenset({ProviderKind.ANTHROPIC})  # OpenAI, Gemini, compatible: later P2 adapters


@dataclass
class _Models:
    """``model_config_id`` → provider model id, shared by every cached adapter."""

    ids: dict[str, str] = field(default_factory=dict)

    def provider_model_id(self, model_config_id: str) -> str:
        return self.ids[model_config_id]


@dataclass
class CredentialProviders:
    system_sessions: async_sessionmaker[AsyncSession]
    keyring: KeyRing
    allow_private_urls: bool = False
    http_client_factory: Callable[[], httpx2.AsyncClient] | None = None
    _models: _Models = field(default_factory=_Models)
    _cache: dict[tuple[UUID, datetime | None], LLMProvider] = field(default_factory=dict)

    async def provider(self, candidate: Candidate, organization_id: UUID) -> LLMProvider:
        if candidate.provider_key not in ADAPTERS or candidate.provider_id is None:
            msg = f"no adapter for provider kind {candidate.provider_key!r} yet"
            raise ProviderUnavailable(msg, provider=candidate.provider_key)
        self._models.ids[str(candidate.model_config_id)] = candidate.model_id
        row = await self._credential(candidate.provider_id, organization_id)
        if row is None or row.status == "invalid":
            msg = "No valid API key is configured for this provider"
            raise AuthError(msg, provider=candidate.provider_key, model=candidate.model_id)
        key = (row.id, row.rotated_at)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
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
        try:
            if row.base_url is not None:
                await check_endpoint(
                    row.base_url,
                    allow_private=row.is_internal_endpoint and self.allow_private_urls,
                )
            adapter = AnthropicProvider(
                api_key=api_key,
                models=self._models,
                base_url=row.base_url,
                http_client_factory=self.http_client_factory,
            )
        except UrlRejectedError as exc:
            raise ProviderUnavailable(exc.message, provider=candidate.provider_key) from exc
        finally:
            del api_key
        self._cache[key] = adapter
        return adapter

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
        for adapter in self._cache.values():
            close = getattr(adapter, "aclose", None)
            if close is not None:
                await close()
        self._cache.clear()

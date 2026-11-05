"""Provider and credential records (05 §4.6). The schema is owned by 0005_providers_credentials.

``provider_credentials`` is a Core table, not an ORM entity: ``aifp_app`` cannot read its sealed
columns, and an entity would select them. Reads go through :data:`CREDENTIAL_READABLE`; only the
worker's unseal path (:mod:`aifp.llm.tasks`, as ``aifp_system``) selects the sealed columns.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    Table,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aifp.core.db import Base

CREDENTIAL_PURPOSE = "provider_credential"  # AAD purpose (09 SC-14)


class ProviderKind(StrEnum):
    ANTHROPIC = "anthropic"
    OPENAI = "openai"
    GEMINI = "gemini"
    OPENAI_COMPATIBLE = "openai_compatible"


class ProviderStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    ERROR = "error"


class CredentialStatus(StrEnum):
    UNTESTED = "untested"
    VALID = "valid"
    INVALID = "invalid"


class ConnectionStatus(StrEnum):
    """What the UI shows per provider (02 FR-LLM-02, plus ``untested``: saved, no result yet)."""

    NOT_CONFIGURED = "not_configured"
    UNTESTED = "untested"
    CONNECTED = "connected"
    INVALID_KEY = "invalid_key"
    UNREACHABLE = "unreachable"


# Connection tests that P1 can run (10 E1.7: Anthropic models list). Other kinds arrive with their
# P2 adapters; until then their tests answer 501 not_implemented.
TESTABLE_KINDS = frozenset({ProviderKind.ANTHROPIC})


class ModelProvider(Base):
    __tablename__ = "model_providers"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id"))
    kind: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    base_url: Mapped[str | None] = mapped_column(Text)
    is_internal_endpoint: Mapped[bool] = mapped_column(server_default="false")
    status: Mapped[str] = mapped_column(Text, server_default="active")
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class ModelConfiguration(Base):
    """The model registry (05 §4.6, 06 §5). Platform rows have ``organization_id IS NULL``."""

    __tablename__ = "model_configurations"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id"))
    provider_id: Mapped[UUID] = mapped_column(ForeignKey("model_providers.id"))
    model_id: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    tier_eligibility: Mapped[list[str]] = mapped_column(ARRAY(Text))
    max_input_tokens: Mapped[int] = mapped_column(Integer)
    max_output_tokens: Mapped[int] = mapped_column(Integer)
    pricing_kind: Mapped[str] = mapped_column(Text, server_default="api")
    pricing_status: Mapped[str] = mapped_column(Text, server_default="unverified")
    price_input_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    price_output_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    price_cache_read_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    price_cache_write_5m_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    price_cache_write_1h_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    price_derived: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    price_tiers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    batch_discount: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    infra_cost_per_hour: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    infra_cost_per_mtok: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    pricing_source_url: Mapped[str | None] = mapped_column(Text)
    pricing_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pricing_verified_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    capabilities: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    effort_levels_allowed: Mapped[list[str]] = mapped_column(ARRAY(Text))
    requires_retention_days: Mapped[int | None] = mapped_column(Integer)
    availability_status: Mapped[str] = mapped_column(Text, server_default="available")
    priority: Mapped[int] = mapped_column(Integer, server_default="100")
    enabled: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class RoutingPolicy(Base):
    """Versioned routing rules (05 §4.6, 06 §9); one active row per (organization, project)."""

    __tablename__ = "routing_policies"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id"))
    project_id: Mapped[UUID | None] = mapped_column()
    name: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer)
    rules: Mapped[dict[str, Any]] = mapped_column(JSONB)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="false")
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


provider_credentials = Table(
    "provider_credentials",
    MetaData(),
    Column("id", Uuid, primary_key=True),
    Column("organization_id", Uuid),
    Column("provider_id", Uuid),
    Column("label", Text),
    Column("ciphertext", LargeBinary),  # sealed: aifp_app has no SELECT
    Column("nonce", LargeBinary),  # sealed: aifp_app has no SELECT
    Column("wrapped_dek", LargeBinary),  # sealed: aifp_app has no SELECT
    Column("kek_id", Integer),
    Column("fingerprint", Text),
    Column("status", Text),
    Column("last_tested_at", DateTime(timezone=True)),
    Column("last_error", JSONB(none_as_null=True)),  # None means SQL NULL, not JSON null
    Column("last_latency_ms", Integer),
    Column("created_by", Uuid),
    Column("created_at", DateTime(timezone=True)),
    Column("rotated_at", DateTime(timezone=True)),
)
CREDENTIALS_TABLE = provider_credentials.name
SEALED_COLUMNS = frozenset({"ciphertext", "nonce", "wrapped_dek"})
CREDENTIAL_READABLE = tuple(c for c in provider_credentials.c if c.name not in SEALED_COLUMNS)
CREDENTIAL_SEALED = tuple(c for c in provider_credentials.c if c.name in SEALED_COLUMNS)


@dataclass(frozen=True, slots=True)
class Credential:
    """The readable columns of a ``provider_credentials`` row (never the sealed payload)."""

    id: UUID
    organization_id: UUID | None
    provider_id: UUID
    label: str
    kek_id: int
    fingerprint: str
    status: CredentialStatus
    last_tested_at: datetime | None
    last_error: dict[str, Any] | None
    last_latency_ms: int | None
    created_by: UUID | None
    created_at: datetime
    rotated_at: datetime | None

    @property
    def connection_status(self) -> ConnectionStatus:
        return connection_status(self.status, self.last_error)


def credential_from_row(row: Any) -> Credential:
    return Credential(
        id=row.id,
        organization_id=row.organization_id,
        provider_id=row.provider_id,
        label=row.label,
        kek_id=row.kek_id,
        fingerprint=row.fingerprint,
        status=CredentialStatus(row.status),
        last_tested_at=row.last_tested_at,
        last_error=row.last_error,
        last_latency_ms=row.last_latency_ms,
        created_by=row.created_by,
        created_at=row.created_at,
        rotated_at=row.rotated_at,
    )


def connection_status(
    status: CredentialStatus | str | None, last_error: dict[str, Any] | None
) -> ConnectionStatus:
    """Derive the provider connection status from its credential (None = no credential)."""
    if status is None:
        return ConnectionStatus.NOT_CONFIGURED
    if last_error is not None and last_error.get("outcome") == "unreachable":
        return ConnectionStatus.UNREACHABLE
    if status == CredentialStatus.VALID:
        return ConnectionStatus.CONNECTED
    if status == CredentialStatus.INVALID:
        return ConnectionStatus.INVALID_KEY
    return ConnectionStatus.UNTESTED

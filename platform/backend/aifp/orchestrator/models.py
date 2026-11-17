"""ORM mappings for the orchestration tables the scheduler reads and writes (05 §4.4).

Foreign keys to tables without an ORM mapping (budgets, project_versions, users) are enforced by
the database and left out here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Integer, SmallInteger, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from aifp.core.db import Base

# Python None must be SQL NULL, not JSON null: the shape checks only accept objects.
NULLABLE_JSON = JSONB(none_as_null=True)


class ExecutionRun(Base):
    __tablename__ = "execution_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column()
    run_no: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    phase: Mapped[str | None] = mapped_column(Text)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    trigger: Mapped[str] = mapped_column(Text, server_default="user")
    requested_by: Mapped[UUID | None] = mapped_column()
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    plan: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    plan_version: Mapped[int] = mapped_column(Integer, server_default="0")
    # The plan-time cost estimate (07 §11.4): {p25_usd, p50_usd, p75_usd, basis, tasks, samples}.
    estimate: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    budget_id: Mapped[UUID | None] = mapped_column()  # the run-level budget (07 §7.1), if any
    git_branch: Mapped[str | None] = mapped_column(Text)
    checkpoint_end_id: Mapped[UUID | None] = mapped_column()
    parent_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("execution_runs.id"))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pause_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pause_mode: Mapped[str | None] = mapped_column(Text)
    paused_reason: Mapped[str | None] = mapped_column(Text)
    llm_calls: Mapped[int] = mapped_column(Integer, server_default="0")
    error: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    wall_clock_limit_s: Mapped[int] = mapped_column(Integer, server_default="28800")
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class ExecutionTask(Base):
    __tablename__ = "execution_tasks"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("execution_runs.id"))
    task_key: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    task_type: Mapped[str] = mapped_column(Text)
    inserted_cause: Mapped[str] = mapped_column(Text, server_default="plan")
    title: Mapped[str] = mapped_column(Text)
    spec: Mapped[dict[str, Any]] = mapped_column(JSONB)
    requirement_keys: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    owned_paths: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    read_paths: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    gates: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    condition: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    priority: Mapped[int] = mapped_column(Integer, server_default="50")
    critical_path: Mapped[int] = mapped_column(Integer, server_default="0")
    estimate: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    complexity_score: Mapped[int | None] = mapped_column(SmallInteger)
    is_mandatory: Mapped[bool] = mapped_column(server_default="true")
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    wait_reason: Mapped[str | None] = mapped_column(Text)
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    attempt_count: Mapped[int] = mapped_column(Integer, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, server_default="3")
    infra_retry_count: Mapped[int] = mapped_column(Integer, server_default="0")
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tier_hint: Mapped[str | None] = mapped_column(Text)
    base_commit: Mapped[str | None] = mapped_column(Text)
    merged_commit: Mapped[str | None] = mapped_column(Text)
    current_agent_execution_id: Mapped[UUID | None] = mapped_column()  # FK, DB-enforced
    result: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    error_fingerprint: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[dict[str, Any] | None] = mapped_column(NULLABLE_JSON)
    timeout_s: Mapped[int] = mapped_column(Integer, server_default="7200")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")


class TaskDependency(Base):
    __tablename__ = "task_dependencies"

    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("execution_runs.id"))
    task_id: Mapped[UUID] = mapped_column(ForeignKey("execution_tasks.id"), primary_key=True)
    depends_on_task_id: Mapped[UUID] = mapped_column(
        ForeignKey("execution_tasks.id"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(Text, server_default="hard")


class FileLease(Base):
    __tablename__ = "file_leases"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[UUID] = mapped_column()
    project_id: Mapped[UUID] = mapped_column()
    run_id: Mapped[UUID] = mapped_column(ForeignKey("execution_runs.id"))
    task_id: Mapped[UUID] = mapped_column(ForeignKey("execution_tasks.id"))
    path_glob: Mapped[str] = mapped_column(Text)
    granted_by: Mapped[str] = mapped_column(Text, server_default="owned_paths")
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default="now()")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

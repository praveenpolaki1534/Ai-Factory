"""Routing policy rules: the shapes stored in ``routing_policies.rules`` (06 §6.4, §9).

- :class:`PlatformRules` is the platform default: the full §6.4 ``table`` plus every setting.
- :class:`OrgRules` is what an organization may override. ``None`` means "inherit".
- :func:`effective` merges platform → organization → project. Scalars: the most specific
  non-null value wins. ``disabled_models`` is a union. ``task_overrides`` and ``tier_models`` merge
  key by key.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Tier = Literal["t1_light", "t2_balanced", "t3_reasoning"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]
ProviderKindName = Literal["anthropic", "openai", "gemini", "openai_compatible"]
TIERS: tuple[Tier, ...] = ("t1_light", "t2_balanced", "t3_reasoning")
EFFORTS: tuple[Effort, ...] = ("low", "medium", "high", "xhigh", "max")


class TaskType(StrEnum):
    """The canonical ``task_type`` enum (03 §7.2): planner-emittable plus system-created."""

    EXTRACT_REQUIREMENTS = "extract_requirements"
    RESEARCH_STACK = "research_stack"
    DESIGN_ARCHITECTURE = "design_architecture"
    DESIGN_DATABASE = "design_database"
    DESIGN_UI = "design_ui"
    SCAFFOLD = "scaffold"
    IMPLEMENT_BACKEND = "implement_backend"
    IMPLEMENT_FRONTEND = "implement_frontend"
    IMPLEMENT_DB_MIGRATION = "implement_db_migration"
    INTEGRATE = "integrate"
    GENERATE_TESTS = "generate_tests"
    DEBUG_FAILURE = "debug_failure"
    REVIEW_CODE = "review_code"
    SECURITY_REVIEW = "security_review"
    GENERATE_DEVOPS = "generate_devops"
    GENERATE_DOCS = "generate_docs"
    EXTRACT_APP_MODEL = "extract_app_model"
    MIGRATE_MODULE = "migrate_module"
    IMPACT_ANALYSIS = "impact_analysis"
    CLASSIFY_INPUT = "classify_input"
    EXTRACT_METADATA = "extract_metadata"
    TRIAGE_FILES = "triage_files"
    SUMMARIZE_DOCUMENT = "summarize_document"
    SUMMARIZE_MODULE = "summarize_module"
    UNIFY_SPEC = "unify_spec"
    GENERATE_TASK_GRAPH = "generate_task_graph"
    ANALYZE_REPOSITORY = "analyze_repository"
    EQUIVALENCE_TRIAGE = "equivalence_triage"
    FAILURE_TRIAGE = "failure_triage"
    FINAL_VALIDATION = "final_validation"
    # The sections of a transformation dossier (18 §4.2): one structured answer each.
    REVERSE_ENGINEER = "reverse_engineer"
    BUSINESS_ANALYSIS = "business_analysis"
    MARKET_RESEARCH = "market_research"
    COMPLIANCE_REVIEW = "compliance_review"
    ARCHITECTURE_OPTIONS = "architecture_options"
    PROCESS_REDESIGN = "process_redesign"
    OPPORTUNITIES = "opportunities"
    COST_MODEL = "cost_model"
    STRATEGY = "strategy"
    WRITE_PRD = "write_prd"
    PROTOTYPE_SPEC = "prototype_spec"
    # System-created, never a task of a plan (no row in execution_tasks): requirement
    # intelligence and the review of the plan.
    CHECK_CONTRADICTIONS = "check_contradictions"
    SCORE_SPECIFICATION = "score_specification"
    REVIEW_PLAN = "review_plan"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class TaskRoute(_Strict):
    role: str = Field(min_length=1, max_length=64)
    tier: Tier
    effort: tuple[Effort, Effort, Effort]  # per complexity band: low / medium / high (06 §6.3)
    max_tokens: int = Field(ge=1, le=128_000)


class FallbackRoute(_Strict):
    tier: Tier
    effort: Effort
    max_tokens: int = Field(ge=1, le=128_000)


class TaskOverride(_Strict):
    tier: Tier | None = None
    effort: Effort | None = None
    pinned: bool = False


class OrgRules(_Strict):
    allowed_providers: list[ProviderKindName] | None = None
    zdr_required: bool | None = None
    local_only: bool | None = None
    max_effort: Effort | None = None
    disabled_models: list[str] = Field(default_factory=list, max_length=200)
    task_overrides: dict[TaskType, TaskOverride] = Field(default_factory=dict)
    tier_models: dict[Tier, str] = Field(default_factory=dict)
    downgradable_task_types: list[TaskType] | None = None


class PlatformRules(_Strict):
    allowed_providers: list[ProviderKindName]
    zdr_required: bool = False
    local_only: bool = False
    max_effort: Effort = "max"
    disabled_models: list[str] = Field(default_factory=list, max_length=200)
    task_overrides: dict[TaskType, TaskOverride] = Field(default_factory=dict)
    tier_models: dict[Tier, str] = Field(default_factory=dict)
    downgradable_task_types: list[TaskType]
    never_downgrade: list[TaskType] = Field(default_factory=list)
    batch_eligible: list[TaskType] = Field(default_factory=list)
    fallback: FallbackRoute
    table: dict[TaskType, TaskRoute]


class EffectiveRules(_Strict):
    """Everything the router needs, resolved for one scope."""

    allowed_providers: list[ProviderKindName]
    zdr_required: bool
    local_only: bool
    max_effort: Effort
    disabled_models: list[str]
    task_overrides: dict[TaskType, TaskOverride]
    tier_models: dict[Tier, str]
    downgradable_task_types: list[TaskType]
    never_downgrade: list[TaskType]
    batch_eligible: list[TaskType]
    fallback: FallbackRoute
    table: dict[TaskType, TaskRoute]


def effective(platform: PlatformRules, *overrides: OrgRules | None) -> EffectiveRules:
    """Merge the platform default with organization (then project) overrides, in that order."""
    merged = platform.model_dump()
    disabled = list(platform.disabled_models)
    task_overrides = dict(platform.task_overrides)
    tier_models = dict(platform.tier_models)
    for override in overrides:
        if override is None:
            continue
        for name in ("allowed_providers", "zdr_required", "local_only", "max_effort"):
            value = getattr(override, name)
            if value is not None:
                merged[name] = value
        if override.downgradable_task_types is not None:
            merged["downgradable_task_types"] = override.downgradable_task_types
        disabled.extend(m for m in override.disabled_models if m not in disabled)
        task_overrides.update(override.task_overrides)
        tier_models.update(override.tier_models)
    merged["disabled_models"] = disabled
    merged["task_overrides"] = task_overrides
    merged["tier_models"] = tier_models
    return EffectiveRules.model_validate(merged)

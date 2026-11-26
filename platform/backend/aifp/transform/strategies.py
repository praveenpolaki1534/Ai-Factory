"""The strategies, the extraction rule and the figures of a dossier, with no model (18 §4.4-4.5).

A model may explain these, compare them and recommend among them. It never produces them:

- :data:`STRATEGIES`: the five ways to carry out a transformation, each with how this platform
  executes it and whether it can today.
- :func:`extraction`: for each module, whether it could stand alone as a service, from how its
  data is tied to the rest. A module that fails stays a module (18 §2 decision 9).
- :func:`migration_tasks` / :func:`improvement_tasks`: what a strategy would have the platform
  build, as planned tasks, so the run estimator can price it from the organization's history.
- :func:`effort_days`, :func:`run_cost`: person-days and hosting ranges from the application's
  size. These are rules of thumb, and every figure made from them is labelled an assumption.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

CRITERIA: tuple[tuple[str, str], ...] = (
    ("development_cost", "Development cost"),
    ("duration", "Implementation duration"),
    ("complexity", "Complexity"),
    ("business_value", "Business value"),
    ("scalability", "Scalability"),
    ("maintainability", "Maintainability"),
    ("operational_risk", "Operational risk"),
    ("growth_potential", "Future growth potential"),
)
CRITERION_KEYS = tuple(key for key, _ in CRITERIA)
# The stack this platform builds a migration to (aifp.api.v1.migrations.TARGET).
BUILT_TARGET = "FastAPI + React + PostgreSQL"
# Flipped when the routing layer of 15 §10 is built (18 T7).
INCREMENTAL_BUILT = True


@dataclass(frozen=True, slots=True)
class Strategy:
    id: str
    name: str
    summary: str
    executed_as: str
    executable: str  # yes, partly, no
    limits: str | None  # what this platform does not do of it, when not "yes"
    # What a migration started for this strategy is asked for (POST …/migrate).
    migrate: Mapping[str, Any]
    # The kinds of approved dossier items it builds after the migration, as feature runs.
    builds: tuple[str, ...]


def strategies() -> tuple[Strategy, ...]:
    incremental = INCREMENTAL_BUILT
    return (
        Strategy(
            "direct", "Direct migration",
            "Keep what the application does and how it looks; change only the technology.",
            "A migration with the same UI and strict preservation: every endpoint, payload and "
            "page as it is, proven by the equivalence gate.",
            "yes", None,
            {"strategy": "complete", "preservation": "strict", "ui": {"mode": "same"}},
            (),
        ),
        Strategy(
            "modernization", "Intelligent modernization",
            "Migrate, and improve the architecture, the interface, performance and "
            "maintainability on the way.",
            "A migration with a modernized layout in the chosen style, then one feature run "
            "per approved architecture, performance, security and test improvement, each held "
            "to the migrated version.",
            "yes", None,
            {"strategy": "complete", "preservation": "rewrite_ui", "ui": {"mode": "modernize"}},
            ("research_finding", "security_risk", "control", "requirement", "architecture"),
        ),
        Strategy(
            "business_transformation", "Business transformation",
            "Redesign the processes that cost people time and add automation where it pays.",
            "The modernization, then feature runs for the approved process redesigns. A "
            "behaviour that changes on purpose is an approved known difference.",
            "yes", None,
            {"strategy": "complete", "preservation": "rewrite_ui", "ui": {"mode": "modernize"}},
            ("research_finding", "security_risk", "control", "requirement", "architecture",
             "process_redesign"),
        ),
        Strategy(
            "platform", "Platform transformation",
            "Turn the application into a platform: reusable services with their own interfaces "
            "and, where there is demand, their own customers.",
            "The business transformation, then a clean boundary and a public API for each "
            "module that passed the extraction check.",
            "partly",
            "Each service is built as a module with its own API inside one deployable. "
            "Separate deployables and their billing are not built by this platform yet.",
            {"strategy": "complete", "preservation": "rewrite_ui", "ui": {"mode": "modernize"}},
            ("research_finding", "security_risk", "control", "requirement", "architecture",
             "process_redesign", "opportunity"),
        ),
        Strategy(
            "incremental", "Incremental migration",
            "Replace the application module by module while the old one keeps running.",
            "A migration with a routing layer in front of both applications: each module is "
            "switched over after its equivalence passes, and switched back if needed.",
            "partly" if incremental else "no",
            (
                "The platform generates the routing layer, the cut-over order and runbook, and "
                "checks each module's recorded answers before the next one starts. Running both "
                "applications on one shared database and switching production routes are your "
                "steps: its checks run the migrated application on its own database."
            ) if incremental else (
                "The routing layer and the per-module cut-over are designed (15 §10) and not "
                "built on this platform yet. The dossier can recommend it; a complete "
                "migration is what can be started today."
            ),
            {"strategy": "incremental", "preservation": "strict", "ui": {"mode": "same"}},
            (),
        ),
    )  # fmt: skip


def by_id() -> dict[str, Strategy]:
    return {s.id: s for s in strategies()}


# --- the application's size --------------------------------------------------------------------


def size_of(facts: Mapping[str, Any]) -> dict[str, int]:
    """What there is to migrate, counted from the AppModel (or the knowledge base's summary for
    a stack without one)."""
    model: Mapping[str, Any] = facts.get("app_model") or {}
    summary: Mapping[str, Any] = facts.get("summary") or {}
    if not model:
        return {
            "modules": int(summary.get("modules") or 0),
            "endpoints": int(summary.get("endpoints") or 0),
            "entities": int(summary.get("tables") or 0),
            "screens": int(summary.get("components") or 0) // 4,
            "integrations": len(summary.get("services") or []),
            "jobs": 0,
            "policies": 0,
        }
    return {
        "modules": len(model.get("modules") or []),
        "endpoints": len(model.get("endpoints") or []),
        "entities": len(model.get("entities") or []),
        "screens": len(model.get("screens") or []),
        "integrations": len(model.get("integrations") or []),
        "jobs": len(model.get("jobs") or []) + len(model.get("events") or []),
        "policies": len(model.get("policies") or []),
    }


def size_tier(size: Mapping[str, int]) -> str:
    """S, M, L or XL by how much there is: endpoints and entities weigh most."""
    weight = size["endpoints"] + 2 * size["entities"] + size["screens"] + 3 * size["integrations"]
    return "S" if weight < 40 else "M" if weight < 150 else "L" if weight < 500 else "XL"


PlannedTask = tuple[str, str]  # (task type, complexity s/m/l)
# Tasks a recommendation of each size adds when it is built as a feature run.
SIZE_TASKS = {"S": 2, "M": 4, "L": 8, "XL": 16}
INCREMENTAL_OVERHEAD = 1.25  # the routing layer and a cut-over checkpoint per module


def migration_tasks(size: Mapping[str, int], *, modern_ui: bool = False) -> list[PlannedTask]:
    """The tasks of a complete migration of an application this size, as the migration planner
    lays them out (aifp.migration.plan): one module task and one test task per module, a screen
    task per module with screens, and the shared ones."""
    modules = max(1, size["modules"])
    screen_modules = min(modules, max(1, size["screens"])) if size["screens"] else 0
    tasks: list[PlannedTask] = [
        ("scaffold", "s"),
        ("implement_db_migration", "m" if size["entities"] <= 12 else "l"),
        ("implement_backend", "m"),  # sign-in with the source's password hashes
    ]
    tasks += [("migrate_module", "m")] * modules
    tasks += [("generate_tests", "m")] * modules
    if size["jobs"]:
        tasks.append(("implement_backend", "m"))
    tasks += [("integrate", "m"), ("review_code", "m")]
    if size["screens"] or modern_ui:
        tasks += [("scaffold", "s"), ("implement_frontend", "m"), ("design_ui", "m")]
        tasks += [("implement_frontend", "m")] * screen_modules
        tasks += [("integrate", "m"), ("generate_tests", "m")]
        if modern_ui:
            tasks += [("design_ui", "m")] * max(1, screen_modules // 2)
    tasks += [("generate_devops", "s"), ("generate_docs", "s")]
    return tasks


def improvement_tasks(sizes: Sequence[str]) -> list[PlannedTask]:
    """The tasks of feature runs for recommendations of these sizes (S, M, L, XL), each with
    its impact analysis and review."""
    tasks: list[PlannedTask] = []
    for size in sizes:
        count = SIZE_TASKS.get(size, SIZE_TASKS["M"])
        tasks += [("impact_analysis", "s"), ("review_code", "s")]
        tasks += [("implement_backend", "m")] * (count // 2)
        tasks += [("implement_frontend", "m")] * (count - count // 2)
    return tasks


def strategy_tasks(
    strategy: Strategy, size: Mapping[str, int], sizes_by_kind: Mapping[str, Sequence[str]]
) -> list[PlannedTask]:
    """What ``strategy`` would have the platform build: the migration, then the improvements
    of the kinds it carries out (``sizes_by_kind``: item kind -> the sizes of its items)."""
    modern = (strategy.migrate.get("ui") or {}).get("mode") == "modernize"
    tasks = migration_tasks(size, modern_ui=modern)
    if strategy.id == "incremental":
        extra = int(len(tasks) * (INCREMENTAL_OVERHEAD - 1))
        tasks += [("integrate", "m")] * max(1, extra)
    for kind in strategy.builds:
        tasks += improvement_tasks(list(sizes_by_kind.get(kind) or []))
    return tasks


# Person-days per element for a team that rewrites by hand, low and high. Rules of thumb for a
# business application: every figure made from them is an assumption.
MANUAL_DAYS: dict[str, tuple[float, float]] = {
    "endpoints": (0.4, 1.0),
    "entities": (0.5, 1.5),
    "screens": (1.0, 2.5),
    "integrations": (2.0, 5.0),
    "jobs": (0.5, 1.5),
    "policies": (0.25, 0.75),
}
FIXED_DAYS = (5.0, 15.0)  # set-up, deployment, cut-over
# A person's days when the platform builds and they review: a share of the manual figure.
REVIEW_SHARE = (0.10, 0.25)


def effort_days(size: Mapping[str, int]) -> dict[str, tuple[int, int]]:
    """Person-days for an application this size: rewritten by hand, and reviewing what the
    platform builds. Ranges, from :data:`MANUAL_DAYS`."""
    low = FIXED_DAYS[0] + sum(size.get(k, 0) * v[0] for k, v in MANUAL_DAYS.items())
    high = FIXED_DAYS[1] + sum(size.get(k, 0) * v[1] for k, v in MANUAL_DAYS.items())
    return {
        "manual_rewrite": (round(low), round(high)),
        "review_with_platform": (max(1, round(low * REVIEW_SHARE[0])),
                                 max(2, round(high * REVIEW_SHARE[1]))),
    }  # fmt: skip


# Monthly hosting of the built target (one application, one managed PostgreSQL, storage, a
# worker when there are jobs), USD low and high by size tier. Order-of-magnitude list prices of
# mainstream clouds: an assumption to check against the client's own provider.
RUN_COST_USD: dict[str, tuple[int, int]] = {
    "S": (40, 150),
    "M": (150, 600),
    "L": (600, 2500),
    "XL": (2500, 10000),
}


def run_cost(size: Mapping[str, int]) -> dict[str, Any]:
    tier = size_tier(size)
    low, high = RUN_COST_USD[tier]
    return {"tier": tier, "monthly_usd": (low, high)}


# --- the extraction rule -----------------------------------------------------------------------

MAX_LINKS = 1  # distinct ties to other modules' data a service candidate may have


def extraction(facts: Mapping[str, Any]) -> list[dict[str, Any]]:
    """For each module of the AppModel, whether it could stand alone as a service, by its data:

    - **its own data**: it owns at least one entity (a module of endpoints only has nothing to
      take with it);
    - **low coupling**: its entities are tied to at most :data:`MAX_LINKS` entity of another
      module (a relation in either direction between the same two entities is one tie; each is
      a join a service boundary would cut).

    Both must hold for ``verdict = candidate``. The two other conditions of 18 §4.5 (a distinct
    scaling or ownership need, and demand for a commercial offer) are not in the code: a person
    or a cited source supplies them. No module is a candidate without a detailed model.
    """
    model: Mapping[str, Any] = facts.get("app_model") or {}
    modules = model.get("modules") or []
    entities = {str(e["id"]): e for e in model.get("entities") or []}
    owner: dict[str, str] = {}
    for module in modules:
        for element in module.get("element_ids") or []:
            if str(element) in entities:
                owner[str(element)] = str(module["id"])
    verdicts: list[dict[str, Any]] = []
    for module in modules:
        module_id = str(module["id"])
        owned = [e for e, m in owner.items() if m == module_id]
        ties: set[tuple[str, str]] = set()  # (its entity, the other module's entity)
        for entity_id, entity in entities.items():
            for relation in entity.get("relations") or []:
                target = str(relation.get("target") or "")
                if target not in entities or target == entity_id:
                    continue
                source_owner, target_owner = owner.get(entity_id), owner.get(target)
                if source_owner == module_id and target_owner != module_id:
                    ties.add((entity_id, target))
                elif target_owner == module_id and source_owner != module_id:
                    ties.add((target, entity_id))
        tied = sorted(
            f"{entities[mine].get('name')} - {entities[other].get('name')}" for mine, other in ties
        )
        own_data = bool(owned)
        low_coupling = own_data and len(ties) <= MAX_LINKS
        reasons: list[str] = []
        if not own_data:
            reasons.append("it owns no data: it is endpoints over other modules' entities")
        elif not low_coupling:
            reasons.append(
                f"its data is tied to {len(ties)} entities of other modules "
                f"({', '.join(tied)}); a service boundary would cut each of those joins"
            )
        endpoints = [e for e in module.get("element_ids") or [] if str(e).startswith("EP-")]
        verdicts.append(
            {
                "module": module_id,
                "name": str(module.get("name") or module_id),
                "entities": [str(entities[e].get("name")) for e in owned],
                "endpoints": len(endpoints),
                "ties": tied,
                "own_data": own_data,
                "low_coupling": low_coupling,
                "verdict": "candidate" if own_data and low_coupling else "keep_module",
                "reasons": reasons,
            }
        )
    return verdicts

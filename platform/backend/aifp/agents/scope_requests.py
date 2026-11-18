"""``scope_feature_request`` job: a person asks for a feature on the scope page; the scope analyst
checks it against the product scope and the platform applies the decision.

- **exists**: a feature already does what the person asks. It is chosen when it was left out
  (after approval it becomes a confirmed requirement in the next release to build); nothing else
  changes.
- **extend**: a related feature exists. The request is added to it: its description, its
  acceptance criteria and, when the change is bigger, its size (and its confirmed requirement
  after approval). A feature a build already delivered keeps its built card: the change becomes a
  feature of the next release to build ("<feature>: <change>") that extends it, and the built
  card says so.
- **new**: nothing related exists: a new feature in the module it belongs to (a new module when
  none fits), chosen, in the release the person picked, else the module's (before approval) or
  the next one to build (after).
- **not_a_feature**: a bug report, a technical task or anything that is not a capability of the
  product: nothing changes; the reason is shown.

A request whose words are exactly a feature's title is answered without a model call. Otherwise
one structured call through the gateway (routing, budgets, ledger), like the proposal: the scope
as data and the person's words wrapped as untrusted. The outcome is kept in the object store
under the job's id, which is the request's id; the api serves it while the page waits.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from aifp.agents import scope as analyst
from aifp.context.builder import ContextItem, build_context
from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore, project_key
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.gateway import CallContext, LLMGateway
from aifp.llm.router import CapabilityNeeds
from aifp.llm.types import AllRoutesFailed, LLMRequest, OutputSchema
from aifp.projects.models import Project
from aifp.requirements import scope as store

log = get_logger(__name__)

REQUEST_JOB = "scope_feature_request"
MAX_OUTPUT_TOKENS = 3_000
MAX_REQUEST_CHARS = 2_000
# The features closest to the request are shown in full; the others by title.
DETAILED = 40
MAX_LISTED = 400
MAX_OUTCOME_BYTES = 64 * 1024

RULES = (
    analyst.COMMON
    + """
A person reviewing the product scope asks for a feature in their own words. Decide where it fits
in the scope and write it. Make exactly one decision:
- "exists": a listed feature already does what the person asks (the same capability, perhaps in
  other words). Put its number in "feature".
- "extend": a listed feature is about the same thing but lacks part of what the person asks. Put
  its number in "feature" and write only the addition: "title" (a short name for it),
  "description" (one to three sentences about the added behaviour), "acceptance" (1 to 4 new
  testable criteria for the added behaviour, not the existing ones) and "size" (the feature's size
  after the addition).
- "new": no listed feature is about it. Write it like the listed features: "title" (a capability,
  not a task), "story" ("As a <role>, I want ... so that ..."), "description" (two or three
  sentences), "roles", 2 to 4 "acceptance" criteria, "priority", "size", and "module": the key of
  a listed module, or a new snake_case key with "module_name" when none fits.
- "not_a_feature": the request is not a capability of the product (a bug report, a technical
  task, a question, a preference about the whole application, or nonsense).
"reason" is always one or two sentences for the person: why this decision, naming the feature.
Prefer "exists" or "extend" over "new" whenever a listed feature serves the same user goal: the
scope must never hold two features for one capability. When the request asks for several
separate capabilities, decide for the main one and name the others in "reason".
Fields the decision does not use are empty strings, empty lists or 0.
"""
)

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["exists", "extend", "new", "not_a_feature"]},
        "feature": {"type": "integer"},
        "reason": {"type": "string"},
        "title": {"type": "string"},
        "story": {"type": "string"},
        "description": {"type": "string"},
        "roles": {"type": "array", "items": {"type": "string"}},
        "acceptance": {"type": "array", "items": {"type": "string"}},
        "module": {"type": "string"},
        "module_name": {"type": "string"},
        "priority": {"type": "string", "enum": ["must", "should", "could"]},
        "size": {"type": "string", "enum": ["S", "M", "L"]},
    },
    "required": [
        "decision",
        "feature",
        "reason",
        "title",
        "story",
        "description",
        "roles",
        "acceptance",
        "module",
        "module_name",
        "priority",
        "size",
    ],
    "additionalProperties": False,
}

_WORD = re.compile(r"[a-z0-9]+")
# Words that say nothing about which feature a request is about.
_COMMON_WORDS = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "into", "able", "can", "want",
        "need", "should", "would", "like", "add", "allow", "user", "users", "feature", "page",
        "when", "have", "has", "are", "was", "will", "each", "their", "them", "they", "its",
    }
)  # fmt: skip


def outcome_key(org_id: UUID, project_id: UUID, request_id: int) -> str:
    return project_key(org_id, project_id, "scope-requests", f"{request_id}.json")


async def request(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    scope_id: UUID,
    text_: str,
    release_no: int | None,
    user_id: UUID,
) -> int | None:
    """Queue the check of a person's request; returns its id (the job's), or None when an
    identical request is being queued by another transaction right now."""
    words = " ".join(text_.split())
    same = hashlib.sha256(words.casefold().encode("utf-8")).hexdigest()[:32]
    job_id = await queue.enqueue_or_active(
        session,
        job_type=REQUEST_JOB,
        payload={
            "project_id": str(project_id),
            "scope_id": str(scope_id),
            "text": words,
            "release_no": release_no,
            "user_id": str(user_id),
        },
        organization_id=organization_id,
        # The same words sent twice while the first is checked: one check.
        dedupe_key=f"scope-request:{scope_id}:{same}",
        queue="agents",
        priority=70,
        max_attempts=3,
    )
    if job_id is not None:
        await queue.notify_workers(session)
    return job_id


async def stored_outcome(
    object_store: ObjectStore, org_id: UUID, project_id: UUID, request_id: int
) -> dict[str, Any] | None:
    key = outcome_key(org_id, project_id, request_id)
    if not await object_store.exists(key):
        return None
    try:
        data = json.loads(await object_store.read_head(key, MAX_OUTCOME_BYTES))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _words(value: str) -> set[str]:
    return {w for w in _WORD.findall(value.casefold()) if len(w) > 2 and w not in _COMMON_WORDS}


def closeness(request_words: set[str], item: store.Item) -> float:
    """How much a feature shares the request's words; its title counts double."""
    title = _words(item.title)
    body = _words(" ".join([item.story, item.description, *item.acceptance]))
    return 2 * len(request_words & title) + len(request_words & body)


def listing(scope: store.Scope, built: int, words: str) -> tuple[str, dict[int, UUID]]:
    """The scope as numbered lines (the closest features in full) and the numbers' features."""
    asked = _words(words)
    items = scope.items[:MAX_LISTED]
    ranked = sorted(items, key=lambda i: closeness(asked, i), reverse=True)
    detailed = {i.id for i in ranked[:DETAILED] if closeness(asked, i) > 0}
    numbers: dict[int, UUID] = {}
    lines: list[str] = []
    for number, item in enumerate(items, start=1):
        numbers[number] = item.id
        state = (
            "built" if store.is_built(item, built) else ("chosen" if item.selected else "left out")
        )
        line = f"[{number}] {item.module_key} | release {item.release_no} | {state} | {item.title}"
        if item.id in detailed:
            line += f"\n    {analyst._line(item.description, 300)}"
            if item.acceptance:
                criteria = "; ".join(analyst._line(a, 120) for a in item.acceptance[:4])
                line += f"\n    Acceptance: {criteria}"
        lines.append(line)
    modules = [
        f"- {m.get('key')} (release {m.get('release')}): {m.get('name')} - {m.get('purpose')}"
        for m in scope.modules
        if isinstance(m, dict)
    ]
    roles = ", ".join(str(r.get("name", "")) for r in scope.roles if isinstance(r, dict))
    text_ = "\n".join(
        [
            f"Domain: {scope.domain or ''}",
            f"Summary: {scope.summary or ''}",
            f"Roles: {roles}",
            "Modules:",
            *modules,
            "",
            f"Features ({len(items)}; the ones closest to the request show their description):",
            *lines,
        ]
    )
    return text_, numbers


def clean(raw: str, numbers: dict[int, UUID]) -> dict[str, Any]:
    """The analyst's decision, cleaned; raises ``ValueError`` when it is not usable."""
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("decision") not in {
        "exists",
        "extend",
        "new",
        "not_a_feature",
    }:
        msg = "the answer has no decision"
        raise ValueError(msg)
    decision = str(data["decision"])
    target: UUID | None = None
    if decision in {"exists", "extend"}:
        number = data.get("feature")
        if type(number) is not int or number not in numbers:
            msg = f"the answer names no listed feature ({number!r})"
            raise ValueError(msg)
        target = numbers[number]
    title = analyst._line(data.get("title"), 300)
    acceptance = [
        analyst._line(a, 300) for a in data.get("acceptance") or [] if analyst._line(a, 300)
    ][:4]
    if decision == "new" and not title:
        msg = "a new feature needs a title"
        raise ValueError(msg)
    if decision == "extend" and not (acceptance or analyst._line(data.get("description"), 10)):
        msg = "an extension needs what to add"
        raise ValueError(msg)
    module = analyst._key(data.get("module")) or "general"
    return {
        "decision": decision,
        "target": target,
        "reason": analyst._line(data.get("reason"), 600),
        "title": title,
        "story": analyst._line(data.get("story"), 2000),
        "description": str(data.get("description") or "").strip()[:4000],
        "roles": [analyst._line(r, 80) for r in data.get("roles") or [] if analyst._line(r, 80)][
            :8
        ],
        "acceptance": acceptance,
        "module": module,
        "module_name": analyst._line(data.get("module_name"), 120)
        or module.replace("_", " ").title(),
        "priority": data.get("priority")
        if data.get("priority") in {"must", "should", "could"}
        else "should",
        "size": data.get("size") if data.get("size") in store.SIZES else "M",
    }


async def _ask(
    gateway: LLMGateway,
    *,
    org_id: UUID,
    project_id: UUID,
    scope_text: str,
    words: str,
) -> tuple[str, float]:
    wrapped = (
        "<untrusted_document>\nThe product scope:\n"
        + scope_text
        + "\n</untrusted_document>\n<untrusted_request>\n"
        + words
        + "\n</untrusted_request>"
    )
    built = build_context(
        [
            ContextItem.of("L1", "playbook:scope_request", RULES),
            ContextItem.of("L5", "project:scope_request", wrapped, required=True),
        ],
        task_type=analyst.TASK_TYPE,
        max_input_tokens=analyst.ASSUMED_WINDOW,
        max_tokens=MAX_OUTPUT_TOKENS,
    )
    answer = await gateway.call(
        CallContext(
            organization_id=org_id,
            project_id=project_id,
            task_type=analyst.TASK_TYPE,
            agent_role=analyst.AGENT_ROLE,
            needs=CapabilityNeeds(structured_output=True),
        ),
        LLMRequest(
            model_config_id="routed",
            system=built.system_blocks,
            messages=(built.first_user_message,),
            output_schema=OutputSchema("scope_request", SCHEMA),
            max_tokens=MAX_OUTPUT_TOKENS,
            stream=False,
        ),
    )
    return answer.response.text, float(answer.cost_usd)


def _norm(value: str) -> str:
    return " ".join(_WORD.findall(value.casefold()))


async def apply(
    session: AsyncSession,
    *,
    project_id: UUID,
    scope_id: UUID,
    decision: dict[str, Any],
    wanted_release: int | None,
    words: str,
) -> dict[str, Any]:
    """Apply a decision to the scope (locked, as it is now); returns the outcome."""
    scope = await store.lock_open(session, project_id, scope_id)
    project = await session.get(Project, project_id)
    if scope is None or project is None:
        return {
            "action": "failed",
            "error": "The scope changed while the request was checked; ask again",
        }
    built = await store.built_through(session, project_id)
    by_id = {i.id: i for i in scope.items}
    target = by_id.get(decision["target"]) if decision.get("target") else None
    if decision["decision"] in {"exists", "extend"} and target is None:
        return {"action": "failed", "error": "The feature it matched is gone; ask again"}
    out: dict[str, Any] = {"reason": decision["reason"]}
    if decision["decision"] == "not_a_feature":
        return {**out, "action": "rejected"}
    module_release = {
        str(m.get("key")): int(m.get("release") or 2) for m in scope.modules if isinstance(m, dict)
    }
    if decision["decision"] == "exists":
        assert target is not None
        release = (
            target.release_no
            if target.selected
            else store.request_release(scope, built, wanted_release, target.release_no)
        )
        chosen = await store.select(session, project, scope, target, release)
        await store.changed(session, project, scope)
        return {
            **out,
            "action": "exists",
            "item_id": str(target.id),
            "title": target.title,
            "module_key": target.module_key,
            "release_no": release,
            "selected_now": chosen,
        }
    if decision["decision"] == "extend":
        assert target is not None
        if not store.is_built(target, built):
            added = await store.extend_item(
                session,
                project,
                scope,
                target,
                addition=decision["description"] or decision["title"],
                acceptance=decision["acceptance"],
                size=decision["size"],
            )
            release = target.release_no
            chosen = False
            if not target.selected:
                release = store.request_release(scope, built, wanted_release, target.release_no)
                fresh = await store.get(session, scope.id)
                assert fresh is not None
                [now] = [i for i in fresh.items if i.id == target.id]
                chosen = await store.select(session, project, scope, now, release)
            await store.changed(session, project, scope)
            return {
                **out,
                "action": "extended",
                "item_id": str(target.id),
                "title": target.title,
                "module_key": target.module_key,
                "release_no": release,
                "selected_now": chosen,
                "added_acceptance": added,
            }
        # Built: the change is a feature of the next release that extends it.
        release = store.request_release(scope, built, wanted_release, built + 1)
        name = decision["title"] or "change"
        title = f"{target.title}: {name}"[:300]
        item_id = await store.add_item(
            session,
            project,
            scope,
            {
                "module": target.module_key,
                "title": title,
                "story": decision["story"] or target.story,
                "description": (
                    f"Extends {target.title}, delivered in release {target.release_no}: "
                    f"{decision['description'] or name}. Keep what it already does working."
                ),
                "roles": decision["roles"] or target.roles,
                "acceptance": decision["acceptance"],
                "priority": target.priority,
                "size": decision["size"],
                "rationale": f"Asked for on the scope page: {words[:500]}",
            },
            release=release,
        )
        await store.note_extension(session, target, release, title)
        await store.changed(session, project, scope)
        return {
            **out,
            "action": "extended",
            "item_id": str(item_id),
            "title": title,
            "module_key": target.module_key,
            "release_no": release,
            "selected_now": True,
            "added_acceptance": decision["acceptance"],
            "extension_of": str(target.id),
            "extension_of_title": target.title,
        }
    # New.
    module = decision["module"]
    if module not in module_release:
        await store.ensure_module(
            session,
            scope,
            module,
            decision["module_name"],
            "",
            store.request_release(scope, built, wanted_release, 2),
        )
    release = store.request_release(scope, built, wanted_release, module_release.get(module, 2))
    fresh = await store.get(session, scope.id)
    assert fresh is not None
    item_id = await store.add_item(
        session,
        project,
        fresh,
        {
            "module": module,
            "title": decision["title"],
            "story": decision["story"],
            "description": decision["description"],
            "roles": decision["roles"],
            "acceptance": decision["acceptance"],
            "priority": decision["priority"],
            "size": decision["size"],
            "rationale": f"Asked for on the scope page: {words[:500]}",
        },
        release=release,
    )
    await store.changed(session, project, scope)
    return {
        **out,
        "action": "added",
        "item_id": str(item_id),
        "title": decision["title"],
        "module_key": module,
        "release_no": release,
        "selected_now": True,
        "added_acceptance": decision["acceptance"],
    }


async def _put(object_store: ObjectStore, key: str, data: dict[str, Any]) -> None:
    with tempfile.TemporaryDirectory(prefix="aifp-scope-request-") as tmp:
        path = Path(tmp) / "outcome.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        await object_store.put_file(key, path, content_type="application/json")


async def handle(ctx: JobContext, gateway: LLMGateway | None, job: Job) -> dict[str, Any]:
    """Check the request and apply it; the outcome is stored and returned."""
    assert job.organization_id is not None
    org_id = job.organization_id
    project_id = UUID(str(job.payload["project_id"]))
    scope_id = UUID(str(job.payload["scope_id"]))
    words = " ".join(str(job.payload.get("text") or "").split())[:MAX_REQUEST_CHARS]
    wanted = job.payload.get("release_no")
    wanted_release = wanted if type(wanted) is int else None
    object_store: ObjectStore = ctx.services["object_store"]
    key = outcome_key(org_id, project_id, job.id)
    done = await stored_outcome(object_store, org_id, project_id, job.id)
    if done is not None:
        return done  # an earlier delivery of this job finished it
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        scope = await store.lock_open(session, project_id, scope_id)
        built = await store.built_through(session, project_id)
    base: dict[str, Any] = {"text": words, "scope_id": str(scope_id), "cost_usd": 0.0}
    if scope is None:
        outcome = {**base, "action": "failed", "error": "The scope is not open to requests"}
        await _put(object_store, key, _finished(outcome))
        return outcome
    same = [i for i in scope.items if _norm(i.title) == _norm(words)]
    numbers: dict[int, UUID] = {}
    cost = 0.0
    if same:
        decision: dict[str, Any] = {
            "decision": "exists",
            "target": same[0].id,
            "reason": f"The scope has this feature: {same[0].title}.",
        }
    else:
        if gateway is None:
            msg = "this worker has no LLM gateway (AIFP_MASTER_KEY is not configured)"
            raise PermanentJobError(msg)
        scope_text, numbers = listing(scope, built, words)
        try:
            raw, cost = await _ask(
                gateway, org_id=org_id, project_id=project_id, scope_text=scope_text, words=words
            )
            decision = clean(raw, numbers)
        except analyst.FINAL_ERRORS as exc:
            outcome = {
                **base,
                "action": "failed",
                "error": f"The analyst could not answer ({exc.code})",
            }
            await _put(object_store, key, _finished(outcome))
            return outcome
        except AllRoutesFailed as exc:
            if not exc.unbuildable:
                raise  # every model failed transiently: the queue retries the job
            outcome = {**base, "action": "failed", "error": "No model is available to check it"}
            await _put(object_store, key, _finished(outcome))
            return outcome
        except ValueError as exc:
            outcome = {
                **base,
                "action": "failed",
                "error": f"The analyst's answer was unusable: {exc}",
            }
            await _put(object_store, key, _finished(outcome))
            return outcome
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        applied = await apply(
            session,
            project_id=project_id,
            scope_id=scope_id,
            decision=decision,
            wanted_release=wanted_release,
            words=words,
        )
    outcome = {**base, **applied, "cost_usd": round(cost, 6)}
    await _put(object_store, key, _finished(outcome))
    log.info(
        "scope.request",
        scope_id=str(scope_id),
        action=outcome.get("action"),
        item_id=outcome.get("item_id"),
    )
    return outcome


def _finished(outcome: dict[str, Any]) -> dict[str, Any]:
    return {**outcome, "finished_at": datetime.now(UTC).isoformat()}


async def scope_feature_request(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = f"{REQUEST_JOB} jobs are organization-scoped"
        raise PermanentJobError(msg)
    if "object_store" not in ctx.services:
        msg = "this worker has no object store"
        raise PermanentJobError(msg)
    gateway: LLMGateway | None = ctx.services.get("llm_gateway")
    await handle(ctx, gateway, job)


HANDLERS: dict[str, Handler] = {REQUEST_JOB: scope_feature_request}

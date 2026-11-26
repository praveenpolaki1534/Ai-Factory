"""The strategy sections of a transformation dossier (18 §4.4-4.6, T3): architecture options,
process simplification, services and monetization, cost, the strategies and the roadmap.

In each, the platform states what it can compute and the writer adds judgement, which is then
held to rules a person can read:

- **Architecture** (``architect``). The stack this platform builds and each module's extraction
  verdict are facts (:mod:`aifp.transform.strategies`). The writer describes the target per
  strategy; a module it would make a service is kept only when its verdict is ``candidate``.
- **Process** (``innovation``). A redesign names a workflow of the business analysis. The
  before figures (steps, steps done by hand) come from that item, the after figures are counted
  from the proposed steps; a redesign that removes nothing is marked as no gain.
- **Opportunities** (``innovation``). An offer that needs a separable service is ``keep
  internal`` unless its module passed extraction; ``pursue`` needs demand evidence (a cited
  source or the client's word) and is ``explore`` without it; a price without either is an
  assumption.
- **Cost** (``cost_analyst``). What each strategy would cost this platform to build is the run
  estimator's range over the tasks it would plan; person-days and hosting are rules of thumb
  labelled as such, and money appears only with the day rate the client stated. The writer
  explains the figures; an amount it writes that the platform did not give is flagged.
- **Strategies** (``strategist``). Five strategies, each with how this platform executes it and
  whether it can. The writer scores them on eight criteria; a score with no item behind it is
  listed as unsupported. A recommendation the platform cannot execute says so, with what it can
  start instead. Approving one strategy selects it for the dossier.
- **Roadmap** (``strategist``). Four horizons. The first year builds on items of the dossier;
  later horizons are scenarios: capped confidence, trigger signals required, no dates, and
  never shown as more than an assumption.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from aifp.agents.transform import (
    EVIDENCE_SCHEMA,
    STRINGS,
    SectionJob,
    allowed_for,
    assign_keys,
    bullets,
    finish_drafts,
    listed,
    obj,
    strings,
    text_of,
    writer,
)
from aifp.core.db import tenant_transaction
from aifp.orchestrator import estimate as cost_estimate
from aifp.transform import facts as fact_pack
from aifp.transform import model, render, strategies
from aifp.transform.model import Draft
from aifp.transform.store import Item

SIZES = ("S", "M", "L", "XL")
STRATEGY_IDS = tuple(s.id for s in strategies.strategies())
_MONEY = re.compile(r"(?:[$€£]\s?\d|\b\d[\d,.]*\s?(?:USD|EUR|GBP|dollars|euros)\b)", re.IGNORECASE)
_DATED = re.compile(r"\b(?:20[2-9]\d|Q[1-4])\b")


def size_label(value: Any) -> str:
    return str(value) if value in SIZES else "M"


def sizes_by_kind(items: Sequence[Item]) -> dict[str, list[str]]:
    """The sizes of the recommendations a strategy could build, by item kind: what a person has
    not rejected, each with the complexity its writer gave it."""
    found: dict[str, list[str]] = {}
    for item in items:
        if item.status == "rejected" or item.item_class == "existing":
            continue
        found.setdefault(item.kind, []).append(size_label(item.data.get("complexity")))
    return found


def usd(value: Any) -> str:
    return f"${Decimal(str(value)):,.2f}"


# --- architecture ------------------------------------------------------------------------------

ARCHITECTURE_INSTRUCTIONS = """Section: architecture options.

This platform builds a migration to {target}. {preferred}

The extraction verdicts below are computed from how each module's data is tied to the others.
A module whose verdict is not "candidate" stays a module: do not make it a service.

1. options: for each strategy id ({ids}), the target architecture that strategy needs: its
   layers and module boundaries, how the data moves from the old schema, the extension points it
   keeps open for later (named, not built), and its risks. Under "services" list ONLY modules
   whose verdict is candidate, and only where the strategy calls for it. A modular monolith is
   the default; say so where it is the right answer.
2. decisions: the architecture decisions the migration cannot avoid (how sign-in and existing
   password hashes carry over, how background work runs, where files live, the error format),
   each with what you decide, why, and the alternatives you set aside.

Design for what is known. Do not add a component for a requirement nobody stated."""

ARCHITECTURE_SCHEMA = obj(
    {
        "options": listed(
            {"strategy": {"type": "string", "enum": list(STRATEGY_IDS)},
             "architecture": {"type": "string"}, "boundaries": STRINGS, "services": STRINGS,
             "data_migration": {"type": "string"}, "extension_points": STRINGS,
             "risks": STRINGS, "based_on": STRINGS, "evidence": EVIDENCE_SCHEMA}
        ),
        "decisions": listed(
            {"title": {"type": "string"}, "decision": {"type": "string"},
             "why": {"type": "string"}, "alternatives": STRINGS, "based_on": STRINGS,
             "evidence": EVIDENCE_SCHEMA}
        ),
    }
)  # fmt: skip


def verdict_items(facts: Mapping[str, Any]) -> list[Draft]:
    """Each module's extraction verdict as an item (no model)."""
    app_model: Mapping[str, Any] = facts.get("app_model") or {}
    entities = {str(e.get("name")): e for e in app_model.get("entities") or []}
    files: Mapping[str, Any] = facts.get("files") or {}
    drafts: list[Draft] = []
    for verdict in strategies.extraction(facts):
        candidate = verdict["verdict"] == "candidate"
        lines = [
            f"- **Its own data:** {', '.join(verdict['entities']) or 'none'}",
            f"- **Tied to other modules' data:** {', '.join(verdict['ties']) or 'nothing'}",
            f"- **Endpoints:** {verdict['endpoints']}",
        ]
        if candidate:
            lines += [
                "",
                "Its data can be separated. Whether it should be depends on two things the code "
                "cannot show: a need to scale, release or own it apart from the rest, and, for a "
                "commercial offer, evidence that someone would pay for it.",
            ]
        else:
            lines += ["", "It stays a module: " + "; ".join(verdict["reasons"]) + "."]
        refs = [
            r
            for name in verdict["entities"]
            for r in fact_pack.refs_of(entities.get(name) or {})[:1]
            if r.split(":", 1)[0] in files
        ]
        drafts.append(
            Draft(
                key=model.slug_key("AR", "EXT", verdict["name"]), kind="extraction_verdict",
                title=(
                    f"{verdict['name']}: could stand alone as a service"
                    if candidate
                    else f"{verdict['name']}: stays a module"
                ),
                body_md="\n".join(lines),
                data={k: verdict[k] for k in ("module", "name", "verdict", "entities", "ties",
                                              "own_data", "low_coupling")},
                evidence=fact_pack.code_evidence(refs)
                or [{"class": "assumption", "ref": "computed from the data model"}],
                confidence=0.8, origin="deterministic",
            )
        )  # fmt: skip
    return drafts


def target_item(job: SectionJob) -> Draft:
    preferred = str(job.dossier.context.get("preferred_stack") or "").strip()
    body = (
        f"This platform builds a migration to **{strategies.BUILT_TARGET}**. Every strategy "
        "below that it can execute targets that stack."
    )
    data: dict[str, Any] = {"built_target": strategies.BUILT_TARGET}
    evidence: list[dict[str, Any]] = [
        {"class": "assumption", "ref": "the target stacks this platform has a kit for"}
    ]
    if preferred:
        body += (
            f"\n\nThe client prefers **{preferred}**. That stack can be recommended and planned "
            "here, but it is not executable on this platform: building to it needs a kit the "
            "platform does not have."
        )
        data["preferred_stack"] = preferred
        evidence.append({"class": "client", "ref": "context:preferred_stack"})
    return Draft(
        key="AR-TARGET", kind="target_stack", title="The stack the migration is built to",
        body_md=body, data=data, evidence=evidence, confidence=1.0, origin="deterministic",
        item_class="mandatory",
    )  # fmt: skip


@writer("architecture")
async def architecture(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    verdicts = verdict_items(job.facts)
    facts_first = [target_item(job), *verdicts]
    if job.gateway is None:
        job.notes.append("no model gateway: only the computed verdicts are listed")
        return facts_first
    candidates = {str(v.data["name"]).lower() for v in verdicts if v.data["verdict"] == "candidate"}
    preferred = str(job.dossier.context.get("preferred_stack") or "").strip()
    answer = await job.ask(
        instructions=ARCHITECTURE_INSTRUCTIONS.format(
            target=strategies.BUILT_TARGET,
            ids=", ".join(STRATEGY_IDS),
            preferred=(
                f"The client prefers {preferred}: you may say what that stack would change, but "
                "describe the target this platform builds."
                if preferred
                else ""
            ),
        ),
        material=[
            ("earlier_sections", render.brief(upstream)),
            ("extraction_verdicts", "\n".join(f"- {v.title}. {v.body_md}" for v in verdicts)
             or "No detailed model: no module was assessed."),
        ],
        schema=ARCHITECTURE_SCHEMA,
        name="architecture_options",
    )  # fmt: skip
    drafts: list[Draft] = []
    seen: set[str] = set()
    for option in answer.get("options") or []:
        strategy = option.get("strategy")
        if strategy not in STRATEGY_IDS or strategy in seen:
            continue
        seen.add(strategy)
        wanted = strings(option.get("services"))
        services = [s for s in wanted if s.lower() in candidates]
        for refused in (s for s in wanted if s.lower() not in candidates):
            job.notes.append(
                f"AR-OPT-{strategy}: {refused!r} was not made a service: its extraction "
                "verdict is not candidate"
            )
        body = text_of(option.get("architecture"))
        for label, values in (
            ("Module boundaries", strings(option.get("boundaries"))),
            ("Services", services),
            ("Extension points kept open (not built)", strings(option.get("extension_points"))),
            ("Risks", strings(option.get("risks"))),
        ):
            if values:
                body += f"\n\n**{label}:**\n{bullets(values)}"
        if text_of(option.get("data_migration")):
            body += f"\n\n**How the data moves:** {text_of(option.get('data_migration'), 2000)}"
        name = strategies.by_id()[strategy].name
        drafts.append(
            Draft(key=f"AR-OPT-{strategy.replace('_', '')}", kind="architecture",
                  title=f"Target architecture for: {name}", body_md=body,
                  data={"strategy": strategy, "services": services},
                  evidence=list(option.get("evidence") or []), item_class="mandatory",
                  depends_on=strings(option.get("based_on")))
        )  # fmt: skip
    decisions = [d for d in answer.get("decisions") or [] if text_of(d.get("title"))]
    titles = [f"Decision: {text_of(d.get('title'), 200)}" for d in decisions]
    for key, title, decision in zip(
        assign_keys("AR-DEC", titles, job.current, job.taken), titles, decisions, strict=True
    ):
        body = text_of(decision.get("decision"))
        if text_of(decision.get("why")):
            body += f"\n\n**Why:** {text_of(decision.get('why'), 1500)}"
        if strings(decision.get("alternatives")):
            body += f"\n\n**Set aside:**\n{bullets(strings(decision.get('alternatives')))}"
        drafts.append(
            Draft(key=key, kind="decision", title=title, body_md=body, data={},
                  evidence=list(decision.get("evidence") or []), item_class="mandatory",
                  depends_on=strings(decision.get("based_on")))
        )  # fmt: skip
    return [*facts_first, *finish_drafts(drafts, allowed_for(job), upstream, job.notes)]


# --- process simplification --------------------------------------------------------------------

PROCESS_INSTRUCTIONS = """Section: process simplification.

For each workflow of the business analysis (kind workflow, key BA-WF-…) that can be made
simpler, propose the workflow as it should be. Name it by the workflow's key.

For each: the proposed steps in order (who acts, what they do, whether a person still does it
by hand, what carries it); the steps of today that disappear; the steps the system takes over;
any decision the system can prepare for a person (and what it shows them); the benefits, for
whom; and the risks, including what could go wrong when a manual check becomes automatic.

A redesign is worth proposing when it does any of these: removes a step; lets the system do
what a person does by hand today (a step marked manual, a command someone must remember to run,
a change made directly in the database); removes a way to make a mistake; or resolves a pain
point the analysis lists for that workflow (kind pain_point). A workflow with manual steps or
pain points normally has one. Leave a workflow out only when it has neither and is already as
short as its purpose allows. Reducing an approval is a risk decision: say who must agree."""

STEP = {"actor": {"type": "string"}, "action": {"type": "string"},
        "manual": {"type": "boolean"}, "system": {"type": "string"}}  # fmt: skip
PROCESS_SCHEMA = obj(
    {
        "redesigns": listed(
            {"workflow": {"type": "string"}, "title": {"type": "string"},
             "proposed_steps": listed(STEP), "removed": STRINGS, "automated": STRINGS,
             "decision_support": {"type": "string"}, "benefits": STRINGS, "risks": STRINGS,
             "complexity": {"type": "string", "enum": list(SIZES)},
             "based_on": STRINGS, "evidence": EVIDENCE_SCHEMA}
        )
    }
)  # fmt: skip


@writer("process")
async def process(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    flows = {i.key: i for i in upstream if i.kind == "workflow" and i.status != "rejected"}
    if not flows:
        job.notes.append("the business analysis lists no workflow: there is nothing to redesign")
        return []
    answer = await job.ask(
        instructions=PROCESS_INSTRUCTIONS,
        material=[("earlier_sections", render.brief(upstream, body_chars=900))],
        schema=PROCESS_SCHEMA,
        name="process_redesign",
    )
    redesigns = []
    if not answer.get("redesigns"):
        job.notes.append(
            f"the writer proposed no redesign for the {len(flows)} "
            f"workflow{'s' if len(flows) != 1 else ''} analysed"
        )
    for entry in answer.get("redesigns") or []:
        key = text_of(entry.get("workflow"), 40)
        if key not in flows:
            job.notes.append(f"a redesign of {key!r} was dropped: no such workflow was analysed")
            continue
        redesigns.append(entry)
    titles = [
        text_of(r.get("title"), 200) or f"Simplify {flows[text_of(r.get('workflow'), 40)].title}"
        for r in redesigns
    ]
    drafts: list[Draft] = []
    for key, title, entry in zip(
        assign_keys("PR", titles, job.current, job.taken), titles, redesigns, strict=True
    ):
        flow = flows[text_of(entry.get("workflow"), 40)]
        steps = [
            {"actor": text_of(s.get("actor"), 80), "action": text_of(s.get("action"), 400),
             "manual": bool(s.get("manual")), "system": text_of(s.get("system"), 120)}
            for s in entry.get("proposed_steps") or []
            if text_of(s.get("action"))
        ][:40]  # fmt: skip
        # Today's figures are the analysed workflow's; tomorrow's are counted, not claimed.
        before = {"steps": len(flow.data.get("steps") or []),
                  "manual": int(flow.data.get("manual_steps") or 0)}  # fmt: skip
        after = {"steps": len(steps), "manual": sum(1 for s in steps if s["manual"])}
        no_gain = after["steps"] >= before["steps"] and after["manual"] >= before["manual"]
        if no_gain:
            job.notes.append(
                f"{key}: the proposed workflow has no fewer steps and no fewer manual steps "
                f"than {flow.key}"
            )
        lines = [
            "| | Today | Proposed |",
            "|---|---|---|",
            f"| Steps | {before['steps']} | {after['steps']} |",
            f"| Done by hand | {before['manual']} | {after['manual']} |",
            "",
            "**Proposed workflow:**",
            *[
                f"{n}. **{s['actor'] or 'someone'}** {s['action']}"
                + (" _(by hand)_" if s["manual"] else "")
                + (f" · {s['system']}" if s["system"] else "")
                for n, s in enumerate(steps, start=1)
            ],
        ]
        for label, field_name in (
            ("Steps that disappear", "removed"),
            ("Taken over by the system", "automated"),
            ("Benefits", "benefits"),
            ("Risks", "risks"),
        ):
            values = strings(entry.get(field_name))
            if values:
                lines += ["", f"**{label}:**", bullets(values)]
        if text_of(entry.get("decision_support")):
            lines += ["", f"**Decision support:** {text_of(entry.get('decision_support'), 1200)}"]
        drafts.append(
            Draft(key=key, kind="process_redesign", title=title, body_md="\n".join(lines),
                  data={"workflow": flow.key, "before": before, "after": after,
                        "no_gain": no_gain, "steps": steps,
                        "complexity": size_label(entry.get("complexity")),
                        "risks": strings(entry.get("risks"))},
                  evidence=list(entry.get("evidence") or []), item_class="improvement",
                  depends_on=[flow.key, *strings(entry.get("based_on"))])
        )  # fmt: skip
    return finish_drafts(drafts, allowed_for(job), upstream, job.notes)


# --- services and monetization -----------------------------------------------------------------

OFFERS = ("microservice", "api_product", "saas", "white_label", "subscription", "usage_api",
          "enterprise_integration")  # fmt: skip
# Offers that need the capability to run apart from the rest of the application.
SEPARABLE_OFFERS = frozenset({"microservice", "api_product", "saas", "white_label", "usage_api"})
VERDICTS = ("pursue", "explore", "keep_internal")
OFFER_LABEL = {
    "microservice": "Independent microservice", "api_product": "API as a service",
    "saas": "Standalone SaaS", "white_label": "White-label solution",
    "subscription": "Subscription service", "usage_api": "Usage-based API",
    "enterprise_integration": "Reusable enterprise integration",
}  # fmt: skip

OPPORTUNITY_INSTRUCTIONS = """Section: services and monetization.

Consider whether a capability of this application could be offered on its own: as a
microservice, an API product, a standalone SaaS, a white-label solution, a subscription, a
usage-based API or a reusable enterprise integration.

For each opportunity worth a person's attention: the capability; the module it lives in (its
name from the extraction verdicts, or empty when it spans modules); the offer; the target
customers; the pricing model (how it would be charged, not a figure unless a source or the
client gives one); the demand and what shows it; the development effort (S, M, L, XL); what it
would cost to operate; the advantage over what exists; the risks; and your verdict:
- "pursue": the module's extraction verdict is candidate AND demand is shown by a cited source
  or the client's statement;
- "explore": promising, demand not shown yet: say what to find out;
- "keep_internal": better kept as part of the application: say why.

Most modules of most applications should be kept internal. A small application with a few
tightly tied modules usually has no service worth extracting: say so in few items rather than
inventing opportunities. Never propose a service only because microservices are fashionable."""

OPPORTUNITY_SCHEMA = obj(
    {
        "opportunities": listed(
            {"capability": {"type": "string"}, "module": {"type": "string"},
             "offer": {"type": "string", "enum": list(OFFERS)},
             "target_customers": {"type": "string"}, "pricing_model": {"type": "string"},
             "demand": {"type": "string"},
             "effort": {"type": "string", "enum": list(SIZES)},
             "operating_cost": {"type": "string"}, "advantage": {"type": "string"},
             "risks": STRINGS, "verdict": {"type": "string", "enum": list(VERDICTS)},
             "why": {"type": "string"}, "based_on": STRINGS, "evidence": EVIDENCE_SCHEMA}
        )
    }
)  # fmt: skip


@writer("opportunities")
async def opportunities(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    verdicts = {
        str(i.data.get("name")).lower(): i for i in upstream if i.kind == "extraction_verdict"
    }
    answer = await job.ask(
        instructions=OPPORTUNITY_INSTRUCTIONS,
        material=[("earlier_sections", render.brief(upstream))],
        schema=OPPORTUNITY_SCHEMA,
        name="opportunities",
    )
    found = [o for o in answer.get("opportunities") or [] if text_of(o.get("capability"))]
    titles = [
        f"{OFFER_LABEL.get(str(o.get('offer')), 'Offer')}: {text_of(o.get('capability'), 160)}"
        for o in found
    ]
    drafts: list[Draft] = []
    for key, title, entry in zip(
        assign_keys("OP", titles, job.current, job.taken), titles, found, strict=True
    ):
        offer = entry.get("offer") if entry.get("offer") in OFFERS else "subscription"
        module = text_of(entry.get("module"), 80)
        risks = strings(entry.get("risks"), 8)
        rows = [
            ("Target customers", text_of(entry.get("target_customers"), 600)),
            ("Pricing model", text_of(entry.get("pricing_model"), 400)),
            ("Demand", text_of(entry.get("demand"), 800)),
            ("Development effort", size_label(entry.get("effort"))),
            ("Operating cost", text_of(entry.get("operating_cost"), 600)),
            ("Advantage", text_of(entry.get("advantage"), 600)),
        ]
        body = "\n".join(f"- **{label}:** {value}" for label, value in rows if value)
        if risks:
            body += f"\n\n**Risks:**\n{bullets(risks)}"
        if text_of(entry.get("why")):
            body += f"\n\n**Why this verdict:** {text_of(entry.get('why'), 1200)}"
        depends = strings(entry.get("based_on"))
        verdict_item = verdicts.get(module.lower())
        if verdict_item is not None:
            depends.append(verdict_item.key)
        drafts.append(
            Draft(key=key, kind="opportunity", title=title, body_md=body,
                  data={"offer": offer, "module": module,
                        "claimed_verdict": entry.get("verdict")
                        if entry.get("verdict") in VERDICTS else "explore",
                        "pricing": text_of(entry.get("pricing_model"), 400),
                        "complexity": size_label(entry.get("effort")), "risks": risks},
                  evidence=list(entry.get("evidence") or []), item_class="future",
                  depends_on=depends)
        )  # fmt: skip
    checked = finish_drafts(drafts, allowed_for(job), upstream, job.notes)
    for draft in checked:
        verdict = str(draft.data.pop("claimed_verdict"))
        module = str(draft.data.get("module") or "")
        extraction = verdicts.get(module.lower())
        candidate = extraction is not None and extraction.data.get("verdict") == "candidate"
        reason = None
        if draft.data["offer"] in SEPARABLE_OFFERS and not candidate and verdict != "keep_internal":
            verdict = "keep_internal"
            reason = (
                f"{module} did not pass the extraction check, so it cannot run apart from the "
                "rest of the application."
                if extraction is not None
                else "No module that passed the extraction check carries this capability."
            )
        elif verdict == "pursue" and not {str(e.get("class")) for e in draft.evidence} & {
            "web",
            "client",
        }:
            verdict = "explore"
            reason = "No cited source or statement from the client shows demand for it yet."
        if reason is not None:
            job.notes.append(f"{draft.key}: verdict set to {verdict.replace('_', ' ')}: {reason}")
            draft.body_md += f"\n\n_The platform set this verdict: {reason}_"
        draft.data = {**draft.data, "verdict": verdict}
        # Whether someone would pay is a claim about the market, whatever code it builds on.
        if "web" not in {str(e.get("class")) for e in draft.evidence}:
            cap = "client" if any(e.get("class") == "client" for e in draft.evidence) \
                else "assumption"  # fmt: skip
            draft.data["basis_cap"] = cap
    return checked


# --- cost --------------------------------------------------------------------------------------

COST_INSTRUCTIONS = """Section: cost.

The figures below were computed by the platform: what each strategy would cost this platform
to build (a range from its run estimator), the person-days of a manual rewrite and of reviewing
what the platform builds, and a monthly hosting range. You explain them. You do not compute,
adjust or add figures: write NO amounts of money and NO numbers of days of your own.

1. drivers: for each strategy id, what makes it cost what it does compared with the direct
   migration, in two or three points, naming the items it would build.
2. savings: for the recommendations of the earlier sections that would save the client time,
   money or risk, say which (by key), what kind of saving, and how it comes about. In words:
   what would no longer need doing, by whom."""

COST_SCHEMA = obj(
    {
        "drivers": listed(
            {"strategy": {"type": "string", "enum": list(STRATEGY_IDS)}, "points": STRINGS}
        ),
        "savings": listed(
            {"item": {"type": "string"},
             "kind": {"type": "string", "enum": ["time", "money", "risk"]},
             "explanation": {"type": "string"}}
        ),
    }
)  # fmt: skip
ESTIMATE_NOTE = "the platform's run estimator over the tasks it would plan"
RULE_OF_THUMB = "a rule of thumb for business applications, not a quote"


async def build_estimates(job: SectionJob) -> dict[str, dict[str, Any]]:
    """What each strategy would cost this platform to build: the run estimator's range over the
    tasks the strategy would plan (aifp.orchestrator.estimate), from the organization's
    finished tasks or the default figures."""
    size = strategies.size_of(job.facts)
    by_kind = sizes_by_kind(job.upstream_items())
    async with job.sessions() as session, tenant_transaction(session, user_id=None,
                                                             org_id=job.org):  # fmt: skip
        history = await cost_estimate.load_history(session, job.org)
    figures: dict[str, dict[str, Any]] = {}
    for strategy in strategies.strategies():
        tasks = strategies.strategy_tasks(strategy, size, by_kind)
        estimated = cost_estimate.estimate(
            (cost_estimate.PlannedCost(task_type, complexity) for task_type, complexity in tasks),
            history,
        )
        figures[strategy.id] = {**estimated, "tasks": len(tasks)}
    return figures


def cost_items(job: SectionJob, figures: Mapping[str, Mapping[str, Any]]) -> list[Draft]:
    size = strategies.size_of(job.facts)
    drafts: list[Draft] = []
    for strategy in strategies.strategies():
        f = figures[strategy.id]
        basis = (
            f"the organization's {f.get('samples', 0)} finished tasks"
            if f.get("basis") == "history"
            else "default figures per task (the organization has too few finished tasks)"
        )
        drafts.append(
            Draft(
                key=f"CO-BUILD-{strategy.id.replace('_', '')}", kind="build_cost",
                title=f"Platform cost to build: {strategy.name}",
                body_md=(
                    f"**{usd(f['p25_usd'])} to {usd(f['p75_usd'])}** in model usage "
                    f"(typical {usd(f['p50_usd'])}), for about {f['tasks']} tasks.\n\n"
                    f"From {basis}. It is what the agents' work costs, not the price of "
                    "people's time, and a run can stop at its budget."
                    + (f"\n\n_{strategy.limits}_" if strategy.limits else "")
                ),
                data={"strategy": strategy.id, "p25_usd": str(f["p25_usd"]),
                      "p50_usd": str(f["p50_usd"]), "p75_usd": str(f["p75_usd"]),
                      "tasks": f["tasks"], "estimate_basis": f.get("basis")},
                evidence=[{"class": "assumption", "ref": ESTIMATE_NOTE}],
                confidence=0.6, origin="deterministic",
            )
        )  # fmt: skip
    days = strategies.effort_days(size)
    manual, review = days["manual_rewrite"], days["review_with_platform"]
    rate = job.dossier.context.get("day_rate_usd")
    lines = [
        "| | Person-days |" + (" Cost |" if rate else ""),
        "|---|---|" + ("---|" if rate else ""),
    ]
    for label, (low, high) in (
        ("Rewriting by hand", manual),
        ("Reviewing what the platform builds", review),
    ):
        money = f" {usd(low * float(rate))} to {usd(high * float(rate))} |" if rate else ""
        lines.append(f"| {label} | {low} to {high} |{money}")
    counted = ", ".join(f"{count} {name}" for name, count in size.items() if count)
    lines += [
        "",
        f"Counted from the application's size ({counted}). {RULE_OF_THUMB.capitalize()}.",
    ]
    if not rate:
        lines.append("No money is shown: the client did not state what a person-day costs.")
    evidence: list[dict[str, Any]] = [{"class": "assumption", "ref": RULE_OF_THUMB}]
    if rate:
        evidence.append({"class": "client", "ref": "context:day_rate_usd"})
    drafts.append(
        Draft(
            key="CO-EFFORT", kind="effort",
            title="People's time: a manual rewrite against a review",
            body_md="\n".join(lines),
            data={"manual_days": list(manual), "review_days": list(review), "size": dict(size),
                  "day_rate_usd": rate, "basis_cap": "assumption"},
            evidence=evidence, confidence=0.4, origin="deterministic",
        )
    )  # fmt: skip
    run = strategies.run_cost(size)
    low, high = run["monthly_usd"]
    drafts.append(
        Draft(
            key="CO-RUN", kind="run_cost", title="Running the migrated application",
            body_md=(
                f"About **{usd(low)} to {usd(high)} a month** to host an application of this "
                f"size (tier {run['tier']}): the application, a managed PostgreSQL, storage, "
                "and a worker when there is background work.\n\nAn order of magnitude from "
                "mainstream clouds' list prices. Check it against the client's own provider "
                "and traffic before relying on it."
            ),
            data={"tier": run["tier"], "monthly_usd": [low, high], "basis_cap": "assumption"},
            evidence=[{"class": "assumption", "ref": "list prices of mainstream clouds"}],
            confidence=0.3, origin="deterministic",
        )
    )  # fmt: skip
    return drafts


@writer("cost")
async def cost(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    figures = await build_estimates(job)
    drafts = cost_items(job, figures)
    if job.gateway is None:
        job.notes.append("no model gateway: the figures are listed without an explanation")
        return drafts
    table = "\n".join(
        f"- {s.id}: {usd(figures[s.id]['p25_usd'])} to {usd(figures[s.id]['p75_usd'])}, "
        f"{figures[s.id]['tasks']} tasks, executable here: {s.executable}"
        for s in strategies.strategies()
    )
    answer = await job.ask(
        instructions=COST_INSTRUCTIONS,
        material=[("earlier_sections", render.brief(upstream, max_chars=16_000)),
                  ("figures", table + "\n\n" + "\n\n".join(d.body_md for d in drafts[-2:]))],
        schema=COST_SCHEMA,
        name="cost_model",
        max_tokens=4_000,
    )  # fmt: skip
    by_strategy = {d.data.get("strategy"): d for d in drafts if d.kind == "build_cost"}
    for entry in answer.get("drivers") or []:
        target = by_strategy.get(entry.get("strategy"))
        points = [p for p in strings(entry.get("points"), 5) if not _MONEY.search(p)]
        if target is not None and points:
            target.body_md += f"\n\n**What drives it:**\n{bullets(points)}"
            target.data = {**target.data, "explained": True}
    known = {i.key: i for i in upstream}
    savings = [s for s in answer.get("savings") or [] if text_of(s.get("item"), 40) in known]
    titles = [f"Saving from {text_of(s.get('item'), 40)}" for s in savings]
    extra: list[Draft] = []
    for key, title, saving in zip(
        assign_keys("CO-SAVE", titles, job.current, job.taken), titles, savings, strict=True
    ):
        item_key = text_of(saving.get("item"), 40)
        explanation = text_of(saving.get("explanation"), 1500)
        invented = bool(_MONEY.search(explanation))
        if invented:
            job.notes.append(f"{key}: the explanation states an amount the platform did not give")
        extra.append(
            Draft(key=key, kind="saving", title=f"{title}: {known[item_key].title}"[:300],
                  body_md=explanation,
                  data={"item": item_key, "saving_kind": saving.get("kind") or "time",
                        "basis_cap": "assumption",
                        **({"assumed_figures": ["amounts in the text"]} if invented else {})},
                  evidence=[{"class": "assumption", "ref": "reasoned from the recommendation"}],
                  item_class=known[item_key].item_class,  # type: ignore[arg-type]
                  depends_on=[item_key])
        )  # fmt: skip
    return [*drafts, *finish_drafts(extra, allowed_for(job), upstream, job.notes)]


# --- the strategies ----------------------------------------------------------------------------

STRATEGY_INSTRUCTIONS = """Section: implementation strategies.

Five strategies are fixed (ids: {ids}). What each means, how this platform executes it, whether
it can today and what it would cost to build are given below. Compare them for THIS client.

1. strategies: for each id, score it from 1 (worst for the client) to 5 (best for the client)
   on: {criteria}. For cost, duration, complexity and operational risk a HIGHER score means
   cheaper, faster, simpler, safer. Give each score one sentence of why, and in based_on the
   keys of the dossier items (or cost items) the score rests on. A score you cannot tie to an
   item is not worth giving: tie it or say what is unknown. Then the strategy's strengths and
   weaknesses for this client.
2. recommendation: the strategy that fits the client's objectives, budget, timeline and team
   best, with the reasons (each tied to an item or to what the client stated), and the
   assumptions you had to make where the client stated nothing. If you recommend a strategy
   this platform cannot execute today, say what should be started instead in the meantime."""

SCORE = obj({"score": {"type": "integer"}, "why": {"type": "string"}, "based_on": STRINGS})
STRATEGY_SCHEMA = obj(
    {
        "strategies": listed(
            {"id": {"type": "string", "enum": list(STRATEGY_IDS)},
             "scores": obj(dict.fromkeys(strategies.CRITERION_KEYS, SCORE)),
             "strengths": STRINGS, "weaknesses": STRINGS}
        ),
        "recommendation": obj(
            {"strategy": {"type": "string", "enum": list(STRATEGY_IDS)}, "reasons": STRINGS,
             "assumptions": STRINGS, "meanwhile": {"type": "string"}, "based_on": STRINGS,
             "evidence": EVIDENCE_SCHEMA}
        ),
    }
)  # fmt: skip
EXECUTABLE_LABEL = {"yes": "Yes", "partly": "Partly", "no": "Not yet"}
# What this platform can start when the recommended strategy is one it cannot execute.
FALLBACK = {"incremental": "direct", "platform": "business_transformation"}


def strategy_key(strategy_id: str) -> str:
    return f"ST-{strategy_id.replace('_', '')}"


@writer("strategy")
async def strategy(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    known = {i.key for i in upstream}
    costs = {str(i.data.get("strategy")): i for i in upstream if i.kind == "build_cost"}
    catalog = strategies.strategies()
    table = "\n".join(
        f"- {s.id} ({s.name}): {s.summary} Executed as: {s.executed_as} Executable here: "
        f"{s.executable}." + (f" Limits: {s.limits}" if s.limits else "")
        + (f" Build cost item {costs[s.id].key}: {costs[s.id].data.get('p25_usd')} to "
           f"{costs[s.id].data.get('p75_usd')} USD." if s.id in costs else "")
        for s in catalog
    )  # fmt: skip
    answered: dict[str, Mapping[str, Any]] = {}
    recommendation: Mapping[str, Any] = {}
    if job.gateway is not None:
        answer = await job.ask(
            instructions=STRATEGY_INSTRUCTIONS.format(
                ids=", ".join(STRATEGY_IDS),
                criteria=", ".join(label.lower() for _, label in strategies.CRITERIA),
            ),
            material=[("earlier_sections", render.brief(upstream, max_chars=30_000)),
                      ("strategies", table)],
            schema=STRATEGY_SCHEMA,
            name="strategy",
        )  # fmt: skip
        answered = {str(s.get("id")): s for s in answer.get("strategies") or []}
        recommendation = answer.get("recommendation") or {}
    else:
        job.notes.append("no model gateway: the strategies are listed without a comparison")
    drafts: list[Draft] = []
    for s in catalog:
        entry = answered.get(s.id) or {}
        scores: dict[str, dict[str, Any]] = {}
        unsupported: list[str] = []
        depends: list[str] = []
        rows = []
        for key, label in strategies.CRITERIA:
            raw = (entry.get("scores") or {}).get(key) or {}
            if not isinstance(raw.get("score"), int):
                continue
            score = min(5, max(1, int(raw["score"])))
            basis = [k for k in strings(raw.get("based_on"), 8) if k in known]
            if not basis:
                unsupported.append(key)
            depends += basis
            scores[key] = {"score": score, "why": text_of(raw.get("why"), 500), "based_on": basis}
            rows.append(f"| {label} | {score} | {text_of(raw.get('why'), 500)} | "
                        f"{', '.join(basis) or '_nothing_'} |")  # fmt: skip
        lines = [
            s.summary,
            "",
            f"- **How this platform executes it:** {s.executed_as}",
            f"- **Executable here today:** {EXECUTABLE_LABEL[s.executable]}"
            + (f". {s.limits}" if s.limits else ""),
        ]
        if s.id in costs:
            lines.append(f"- **Platform cost to build:** see {costs[s.id].key}")
            depends.append(costs[s.id].key)
        if rows:
            lines += ["", "| Criterion | Score (5 is best for the client) | Why | Rests on |",
                      "|---|---|---|---|", *rows]  # fmt: skip
        for label, field_name in (("Strengths", "strengths"), ("Weaknesses", "weaknesses")):
            values = strings(entry.get(field_name), 6)
            if values:
                lines += ["", f"**{label}:**", bullets(values)]
        if unsupported:
            job.notes.append(
                f"{strategy_key(s.id)}: {len(unsupported)} scores rest on no item of the dossier: "
                + ", ".join(unsupported)
            )
            lines += ["", "_Scores that rest on no item of this dossier, and are opinion: "
                          + ", ".join(unsupported).replace("_", " ") + "._"]  # fmt: skip
        drafts.append(
            Draft(key=strategy_key(s.id), kind="strategy", title=f"Strategy: {s.name}",
                  body_md="\n".join(lines),
                  data={"strategy": s.id, "executable": s.executable, "scores": scores,
                        "unsupported_scores": unsupported,
                        "total": sum(v["score"] for v in scores.values()),
                        "basis_cap": "assumption"},
                  evidence=[{"class": "assumption", "ref": "a comparison, not a measurement"}],
                  item_class="mandatory", depends_on=list(dict.fromkeys(depends)),
                  origin="model" if scores else "deterministic")
        )  # fmt: skip
    chosen = recommendation.get("strategy")
    if chosen in STRATEGY_IDS:
        picked = strategies.by_id()[str(chosen)]
        body = f"**{picked.name}.**"
        for label, field_name in (("Why", "reasons"), ("Assumptions made", "assumptions")):
            values = strings(recommendation.get(field_name), 8)
            if values:
                body += f"\n\n**{label}:**\n{bullets(values)}"
        data: dict[str, Any] = {"strategy": picked.id, "executable": picked.executable,
                                "basis_cap": "assumption"}  # fmt: skip
        if picked.executable == "no":
            fallback = strategies.by_id()[FALLBACK.get(picked.id, "direct")]
            data["start_instead"] = fallback.id
            body += (
                f"\n\n_This platform cannot execute it today. {picked.limits} What can be "
                f"started now is **{fallback.name}**._"
            )
            job.notes.append(f"the recommended strategy ({picked.id}) is not executable here")
        elif picked.limits:
            body += f"\n\n_{picked.limits}_"
        if text_of(recommendation.get("meanwhile")):
            body += f"\n\n**In the meantime:** {text_of(recommendation.get('meanwhile'), 800)}"
        recommended = Draft(
            key="ST-RECOMMENDED", kind="recommendation", title="Recommended strategy",
            body_md=body, data=data, evidence=list(recommendation.get("evidence") or []),
            item_class="mandatory",
            depends_on=[strategy_key(picked.id), *strings(recommendation.get("based_on"))],
        )  # fmt: skip
        checked = finish_drafts([recommended], allowed_for(job), [*upstream], job.notes)
        drafts = [*checked, *drafts]
    return drafts


# --- the roadmap -------------------------------------------------------------------------------

HORIZONS: tuple[tuple[str, str, float], ...] = (
    ("0-1", "Year 0 to 1", 0.9),
    ("1-3", "Years 1 to 3", 0.7),
    ("3-5", "Years 3 to 5", 0.5),
    ("5-10", "Years 5 to 10", 0.3),
)
HORIZON_KEYS = tuple(h[0] for h in HORIZONS)
SCENARIO_HORIZONS = frozenset({"3-5", "5-10"})

ROADMAP_INSTRUCTIONS = """Section: product roadmap, the next ten years in four horizons.

- "0-1": the migration, stabilisation and the essential improvements. Concrete: each entry
  builds on items of this dossier (list their keys in builds_on).
- "1-3": automation, AI where it measurably helps, process optimisation, scale.
- "3-5": platform expansion, integrations, reusable services, new revenue.
- "5-10": market expansion, emerging technology, long-term evolution.

Rules:
- Horizons after the first year are SCENARIOS, not predictions. For each give a confidence
  between 0 and 1, the trigger signals that should make the client look at it again ("when
  support tickets about X pass Y a month", "when a second client asks for Z"), and the
  assumptions it depends on.
- No dates and no quarters. A horizon is not a deadline.
- Keep the architecture's extension points in mind: name what must stay possible, not what to
  build now.
- Five entries at most per horizon. Fewer, well grounded, is better."""

ROADMAP_SCHEMA = obj(
    {
        "entries": listed(
            {"horizon": {"type": "string", "enum": list(HORIZON_KEYS)},
             "title": {"type": "string"}, "detail": {"type": "string"},
             "builds_on": STRINGS, "confidence": {"type": "number"},
             "trigger_signals": STRINGS, "assumptions": STRINGS,
             "evidence": EVIDENCE_SCHEMA}
        )
    }
)  # fmt: skip
MAX_PER_HORIZON = 5


@writer("roadmap")
async def roadmap(job: SectionJob) -> list[Draft]:
    upstream = job.upstream_items()
    answer = await job.ask(
        instructions=ROADMAP_INSTRUCTIONS,
        material=[("earlier_sections", render.brief(upstream, max_chars=30_000))],
        schema=ROADMAP_SCHEMA,
        name="roadmap",
    )
    caps = {key: cap for key, _, cap in HORIZONS}
    labels = {key: label for key, label, _ in HORIZONS}
    per_horizon: dict[str, int] = {}
    entries = []
    for entry in answer.get("entries") or []:
        horizon = entry.get("horizon")
        if horizon not in caps or not text_of(entry.get("title")):
            continue
        per_horizon[horizon] = per_horizon.get(horizon, 0) + 1
        if per_horizon[horizon] <= MAX_PER_HORIZON:
            entries.append(entry)
    entries.sort(key=lambda e: HORIZON_KEYS.index(e["horizon"]))
    titles = [f"{labels[e['horizon']]}: {text_of(e.get('title'), 200)}" for e in entries]
    drafts: list[Draft] = []
    for key, title, entry in zip(
        assign_keys("RM", titles, job.current, job.taken), titles, entries, strict=True
    ):
        horizon = str(entry["horizon"])
        signals = strings(entry.get("trigger_signals"), 6)
        assumptions = strings(entry.get("assumptions"), 6)
        detail = text_of(entry.get("detail"))
        confidence = entry.get("confidence")
        confidence = min(caps[horizon], float(confidence)) if isinstance(
            confidence, int | float) else caps[horizon]  # fmt: skip
        later = horizon != "0-1"
        data: dict[str, Any] = {"horizon": horizon, "trigger_signals": signals,
                                "assumptions": assumptions}  # fmt: skip
        body = detail
        if later:
            body += f"\n\n_A scenario, not a prediction. Confidence {confidence:.0%}._"
            if signals:
                body += f"\n\n**Look at it again when:**\n{bullets(signals)}"
            else:
                data["no_trigger"] = True
                job.notes.append(f"{key}: a later-horizon entry names no trigger signal")
            if _DATED.search(f"{title} {detail}"):
                data["dated"] = True
                job.notes.append(f"{key}: a scenario names a date; a horizon is not a deadline")
        if assumptions:
            body += f"\n\n**Depends on:**\n{bullets(assumptions)}"
        if horizon in SCENARIO_HORIZONS or later:
            data["basis_cap"] = "assumption"
        drafts.append(
            Draft(key=key, kind="roadmap_entry", title=title, body_md=body, data=data,
                  evidence=list(entry.get("evidence") or []), confidence=confidence,
                  item_class="future" if later else "improvement",
                  depends_on=strings(entry.get("builds_on")))
        )  # fmt: skip
    checked = finish_drafts(drafts, allowed_for(job), upstream, job.notes)
    for draft in checked:
        if draft.data["horizon"] == "0-1" and not draft.depends_on:
            draft.data = {**draft.data, "unanchored": True}
            job.notes.append(f"{draft.key}: a first-year entry builds on no item of the dossier")
    return checked

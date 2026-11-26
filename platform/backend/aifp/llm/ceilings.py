"""The default token ceiling of a task (07 §7.2; gap analysis G-06). Pure, no I/O.

A task's budget row counts tokens the way they are priced: input, cache writes and output in
full, cache reads at a tenth (:attr:`aifp.llm.ledger.UsageRow.budget_tokens`). The ceiling is what
a task may count across all its attempts when its project sets no ``max_tokens_per_task``.

**Why there is one.** The loop guards bound one attempt (tool turns, time, repetition) and the
attempt count bounds the counted attempts. They do not bound what is given back uncounted:
infrastructure retries, change-request rounds, context checkpoints, a budget or limit refusal, a
session's own turns. A task that keeps coming back that way had no token limit at all.

**How it is sized.** From what a task can use while its guards hold, so a task that behaves
never meets it:

- one attempt writes its context once and re-reads it every turn from the cache at a tenth:
  ``C + TURNS x (C / 10 + TURN_NEW_TOKENS)``, with ``C`` the task type's context cap
  (:func:`aifp.context.builder.context_cap`: 96,000 for implementation), :data:`TURNS` the roles'
  tool-turn limit (80, ``playbooks/agents.yaml``) and :data:`TURN_NEW_TOKENS` what a turn adds
  (a tool result written to the cache plus the answer: 4,000);
- for implementation that is 96,000 + 80 x 13,600 = 1,184,000 an attempt, and three attempts
  (the default attempt limit) are 3,552,000: :data:`BASE_TOKENS` is that, rounded to 3.6M;
- the planner's size scales it (:data:`SIZE`: s 0.5, m 1, l 2; unsized counts as m), and so does
  the task type's context relative to implementation's (:data:`TYPE`: 200k-context design and
  requirements work 2, 48k-context documents 0.5, 16k-context classification 0.25).

So a small implementation task may count 1.8M tokens, a medium one 3.6M, a large one 7.2M and a
large architecture task 14.4M. The first real builds averaged USD 0.19 a task
(:mod:`aifp.orchestrator.estimate`), a few hundred thousand counted tokens: the smallest
implementation ceiling is several times that.

**Retries** (attempts after the first) may use :data:`RETRY_SHARE_PCT` of the ceiling: two of
the three attempts it is sized for. A person's retry lifts the share to the whole ceiling
(:mod:`aifp.orchestrator.service`).

``tests/unit/test_task_ceiling.py`` keeps :data:`TYPE` equal to the context caps.
"""

from __future__ import annotations

TURNS = 80
TURN_NEW_TOKENS = 4_000
ATTEMPTS = 3
BASE_CONTEXT = 96_000  # an implementation task's context cap
BASE_TOKENS = 3_600_000  # a medium implementation task: three full-length attempts, rounded
RETRY_SHARE_PCT = 67
SIZE: dict[str, float] = {"s": 0.5, "m": 1.0, "l": 2.0}
# The task type's context cap over BASE_CONTEXT. Types not listed are 96k work (implementation,
# tests, review, debugging): 1.
TYPE: dict[str, float] = {
    **dict.fromkeys(("classify_input", "extract_metadata", "triage_files", "failure_triage"), 0.25),
    # One structured call over requirements or a plan (aifp.agents.contradictions, planreview).
    **dict.fromkeys(("check_contradictions", "review_plan"), 0.33),
    "score_specification": 0.5,
    # One structured answer per dossier section (aifp.agents.transform).
    **dict.fromkeys(
        (
            "reverse_engineer",
            "business_analysis",
            "market_research",
            "compliance_review",
            "architecture_options",
            "process_redesign",
            "opportunities",
            "cost_model",
            "strategy",
            "write_prd",
            "prototype_spec",
        ),
        0.67,  # a 64k context over the 96k base
    ),
    **dict.fromkeys(
        ("summarize_document", "summarize_module", "generate_docs", "generate_devops"), 0.5
    ),
    **dict.fromkeys(
        (
            "design_architecture",
            "design_database",
            "generate_task_graph",
            "unify_spec",
            "extract_requirements",
            "extract_app_model",
            "security_review",
        ),
        2.0,
    ),
}
MIN_TOKENS = 400_000  # never below the limit the platform started with (07 §7.1)


def attempt_tokens(context_cap: int) -> int:
    """What one full-length attempt counts at a context of ``context_cap`` tokens."""
    return context_cap + TURNS * (context_cap // 10 + TURN_NEW_TOKENS)


def task_ceiling_tokens(task_type: str | None, complexity: str | None) -> int:
    """The default token limit of a task's budget: :data:`BASE_TOKENS` scaled by the planner's
    size and the task type's context. An unknown type or size counts as medium implementation."""
    size = SIZE.get((complexity or "m").lower(), 1.0)
    kind = TYPE.get(task_type or "", 1.0)
    return max(MIN_TOKENS, round(BASE_TOKENS * size * kind))

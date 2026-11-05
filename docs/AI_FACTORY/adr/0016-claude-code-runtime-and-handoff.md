# ADR-016 — Claude Code as an agent runtime and as the customer hand-off, without subscription login

> **Status:** Proposed · **Owner:** Tech lead · **Date:** 2026-11-05
> **Summary row:** [03 §3](../03_SYSTEM_ARCHITECTURE.md#3-architecture-decision-records-summary).

## Context

The product owner asked whether the platform can "use the Anthropic CLI through sessions", so that customers can attach their own Claude Code session to develop their projects and continue later. That request covers three different designs, and Anthropic's terms treat them differently.

Facts from the official Claude Code and Agent SDK documentation (checked 2026-11-05):

- **No subscription login for third-party products.** The [Agent SDK overview](https://code.claude.com/docs/en/agent-sdk/overview.md) says: *"Unless previously approved, Anthropic does not allow third party developers to offer claude.ai login or rate limits for their products, including agents built on the Claude Agent SDK."* We read this as covering subscription tokens (`claude setup-token`, `CLAUDE_CODE_OAUTH_TOKEN`) as well. The SDK falls under the Commercial Terms when it powers a product for end users.
- **Supported authentication.** `ANTHROPIC_API_KEY`, Amazon Bedrock, Google Vertex AI, Microsoft Foundry and Claude Platform on AWS ([quickstart](https://code.claude.com/docs/en/agent-sdk/quickstart.md#setup)).
- **Credential-injecting gateway.** Claude Code and the Agent SDK can call an LLM gateway through `ANTHROPIC_BASE_URL`, with a gateway token in `ANTHROPIC_AUTH_TOKEN`. Anthropic recommends a proxy outside the sandbox that injects the real key ([hosting](https://code.claude.com/docs/en/agent-sdk/hosting.md), [secure deployment](https://code.claude.com/docs/en/agent-sdk/secure-deployment.md), [LLM gateway](https://code.claude.com/docs/en/llm-gateway.md)).
- **Headless use.** Claude Code runs headless with `claude -p … --output-format stream-json` and explicit permission modes and allowed tools ([headless](https://code.claude.com/docs/en/headless.md)).

What is true today: provider keys are sealed per organization (E1.7, ADR-013). Agents will use our own runtime with native adapters (ADR-007, 04, 08) from P3. ADR-015 already keeps a CLI-compatible `.ai-factory/` folder in every generated project.

## Options considered

| Option | Pros | Cons | Cost / effort |
|---|---|---|---|
| A — Customers connect their Claude subscription (Pro/Max/Team) to the hosted platform | No API bill for the customer | **Not allowed without Anthropic's prior approval**; personal rate limits; subscription tokens would sit in our database and sandboxes | Blocked |
| B — Claude Code / Agent SDK as an *optional* agent runtime inside sandboxes, paid with the org's own API key or cloud credentials through our gateway | Supported pattern; Claude Code's tool loop, file editing and permission model come ready-made; keys never enter sandboxes | Amends ADR-013 (model calls start inside the sandbox; the gateway holds the key); less control over the context layers and prompt caching (07); Anthropic-format only; about 1 GiB RAM per agent | Gateway endpoint in P2 (Anthropic Messages format, per-task tokens, budget checks); runtime adapter in P3 |
| C — Hand-off: customers continue in **their own** Claude Code on their own machine | Allowed: their account, their machine; reuses ADR-015 and the `ai-factory` CLI skills (`/aif-implement` continues the plan) | Work done outside the platform is invisible until it returns (Git re-import, P5) | Export with `.ai-factory/` (P4 ZIP, P9 Git) + a "Continue in Claude Code" guide on the Delivery screen |
| D — Status quo: native runtime only, no hand-off guidance | No change | Ignores a real customer need | — |

## Decision

Proposed: **C now and B as an option; reject A.**
- **C** needs no new architecture: ADR-015 plus documentation and a Delivery-screen guide.
- **B** is decided before P3 starts. Either way, the P2 LLM gateway exposes an Anthropic-compatible endpoint authenticated with short-lived per-task tokens, so B stays possible without rework.
- **A** is not built unless Anthropic approves it in writing.

## Consequences

- Customer keys stay in `provider_credentials` (E1.7). Sandboxes receive only `ANTHROPIC_BASE_URL` and a per-task token that is scoped, short-lived and budget-checked by the gateway. That token can be spent by code inside the sandbox, so budgets and egress rules (07 §7, 09 SC-32) are the limit.
- Follow-up:
  - **E2.x:** gateway endpoint in Anthropic Messages format, per-task tokens, usage recorded in `model_usage`.
  - **E3.x:** spike comparing the native runtime with the Agent SDK runtime on golden tasks (cost, success rate, latency), plus an ADR-013 amendment if B is accepted.
  - **E4.x and E9.x:** a "Continue in Claude Code" hand-off (export includes `.ai-factory/` and install instructions for the `ai-factory` CLI).
- Documents to update when accepted: 03 §3 (ADR-013 amendment), 04 (runtime choice per role), 06 (gateway endpoint), 08, 09 (SC-16 and SC-32 wording), 02 (FR-DEL hand-off).

## Revisit when

Anthropic approves subscription login for this product. Or the P3 spike shows the Agent SDK runtime within 10% of the native runtime's cost per completed task with an equal or better success rate; that would make it the default.

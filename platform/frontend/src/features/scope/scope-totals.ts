/**
 * Pure helpers for the product scope page (`ScopePage.tsx`): the person's choice per feature, the
 * rough tasks and cost a selection implies per release, and grouping, filtering and labels for
 * display. No React and no requests, so every rule here is unit tested.
 */
import type { Scope, ScopeChoice, ScopeItem } from "@/features/scope/queries";
import { formatUsdNumber } from "@/lib/format";

// ---------------------------------------------------------------- effort

/**
 * Rough effort per feature size, the same numbers the API uses (`aifp/requirements/scope.py`):
 * shown before approval, never billed. An unknown size counts as M there too.
 */
const TASKS_BY_SIZE: Partial<Record<string, number>> = { S: 1, M: 2, L: 4 };
const COST_BY_SIZE: Partial<Record<string, number>> = { S: 1, M: 2.5, L: 6 };

export interface Effort {
  tasks: number;
  costUsd: number;
}

export function effort(size: string): Effort {
  return { tasks: TASKS_BY_SIZE[size] ?? 2, costUsd: COST_BY_SIZE[size] ?? 2.5 };
}

/** What each size means to the scope analyst. */
export const SIZE_HINT: Partial<Record<string, string>> = {
  S: "one screen or endpoint",
  M: "a screen with its API and data",
  L: "a workflow across several screens, or an integration",
};

// ---------------------------------------------------------------- releases and priorities

/** The page offers releases 1 to 5; the API accepts 1 to 9. Release 1 is the MVP. */
export const RELEASE_CHOICES = 5;
export const MAX_RELEASE = 9;

export function releaseLabel(release: number): string {
  return release === 1 ? "Phase 1 (MVP)" : `Phase ${String(release)}`;
}

/** Releases 1 to 5, extended to a feature's own release when that is later. */
export function releaseOptions(current: number): number[] {
  const last = Math.min(MAX_RELEASE, Math.max(RELEASE_CHOICES, current));
  return Array.from({ length: last }, (_, index) => index + 1);
}

type ChoicePriority = NonNullable<ScopeChoice["priority"]>;

const CHOICE_PRIORITIES: ReadonlySet<string> = new Set<ChoicePriority>([
  "must",
  "should",
  "could",
  "wont",
]);

/** What the page offers; a feature that already has another priority keeps it as an option. */
export const PRIORITY_CHOICES: readonly string[] = ["must", "should", "could"];

export function isChoicePriority(value: string): value is ChoicePriority {
  return CHOICE_PRIORITIES.has(value);
}

export function priorityOptions(current: string): string[] {
  return PRIORITY_CHOICES.includes(current)
    ? [...PRIORITY_CHOICES]
    : [...PRIORITY_CHOICES, current];
}

// ---------------------------------------------------------------- the person's choices

/** One feature as the person has set it on this page, before approval. */
export interface Choice {
  selected: boolean;
  priority: string;
  release: number;
}

export type Choices = Readonly<Record<string, Choice>>;

/** The local choice for a feature, else what the API stored (its defaults). */
export function choiceOf(choices: Choices, item: ScopeItem): Choice {
  return (
    choices[item.id] ?? {
      selected: item.selected,
      priority: item.priority,
      release: item.release_no,
    }
  );
}

export function initialChoices(items: readonly ScopeItem[]): Record<string, Choice> {
  return Object.fromEntries(items.map((item) => [item.id, choiceOf({}, item)]));
}

export function withChoice(
  choices: Choices,
  item: ScopeItem,
  patch: Partial<Choice>,
): Record<string, Choice> {
  return { ...choices, [item.id]: { ...choiceOf(choices, item), ...patch } };
}

/** Select or unselect several features at once (a module's checkbox). */
export function withSelection(
  choices: Choices,
  items: readonly ScopeItem[],
  selected: boolean,
): Record<string, Choice> {
  const next: Record<string, Choice> = { ...choices };
  for (const item of items) next[item.id] = { ...choiceOf(choices, item), selected };
  return next;
}

export interface Selection {
  selected: number;
  total: number;
  state: "all" | "some" | "none";
}

export function selectionOf(items: readonly ScopeItem[], choices: Choices): Selection {
  const selected = items.filter((item) => choiceOf(choices, item).selected).length;
  const state = selected === 0 ? "none" : selected === items.length ? "all" : "some";
  return { selected, total: items.length, state };
}

/** The approval body: every feature with its current local state (`ChoiceIn`). */
export function approvalChoices(items: readonly ScopeItem[], choices: Choices): ScopeChoice[] {
  return items.map((item) => {
    const choice = choiceOf(choices, item);
    return {
      id: item.id,
      selected: choice.selected,
      // An unknown priority is left as it is rather than rejected by the API.
      priority: isChoicePriority(choice.priority) ? choice.priority : null,
      release_no: choice.release,
    };
  });
}

// ---------------------------------------------------------------- totals per release

export interface ReleaseTotal {
  release: number;
  features: number;
  tasks: number;
  costUsd: number;
}

export interface Totals {
  releases: ReleaseTotal[];
  features: number;
  tasks: number;
  costUsd: number;
}

function cents(value: number): number {
  return Math.round(value * 100) / 100;
}

/** Selected features per release with the rough tasks and cost they imply, releases in order. */
export function scopeTotals(items: readonly ScopeItem[], choices: Choices): Totals {
  const byRelease = new Map<number, ReleaseTotal>();
  for (const item of items) {
    const choice = choiceOf(choices, item);
    if (!choice.selected) continue;
    const entry = byRelease.get(choice.release) ?? {
      release: choice.release,
      features: 0,
      tasks: 0,
      costUsd: 0,
    };
    const { tasks, costUsd } = effort(item.size);
    byRelease.set(choice.release, {
      ...entry,
      features: entry.features + 1,
      tasks: entry.tasks + tasks,
      costUsd: entry.costUsd + costUsd,
    });
  }
  const releases = [...byRelease.values()]
    .sort((a, b) => a.release - b.release)
    .map((r) => ({ ...r, costUsd: cents(r.costUsd) }));
  return {
    releases,
    features: releases.reduce((sum, r) => sum + r.features, 0),
    tasks: releases.reduce((sum, r) => sum + r.tasks, 0),
    costUsd: cents(releases.reduce((sum, r) => sum + r.costUsd, 0)),
  };
}

function numberFrom(value: unknown): number | null {
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** The totals the API stored per release (`{"1": {features, tasks, cost_usd}}`), in order. */
export function parseReleases(raw: Scope["releases"]): ReleaseTotal[] {
  const out: ReleaseTotal[] = [];
  for (const [key, value] of Object.entries(raw)) {
    const release = Number(key);
    if (!Number.isInteger(release) || release < 1 || !isRecord(value)) continue;
    out.push({
      release,
      features: numberFrom(value.features) ?? 0,
      tasks: numberFrom(value.tasks) ?? 0,
      costUsd: numberFrom(value.cost_usd) ?? 0,
    });
  }
  return out.sort((a, b) => a.release - b.release);
}

// ---------------------------------------------------------------- modules, roles and grouping

export interface ModuleInfo {
  key: string;
  name: string;
  purpose: string;
}

export interface RoleInfo {
  name: string;
  description: string;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/** `order_management` → "Order management". */
export function humanizeKey(key: string): string {
  const words = key.replace(/[_-]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "";
}

/** `modules` is typed as plain objects; read `{key, name, purpose}` field by field. */
export function parseModules(raw: Scope["modules"]): ModuleInfo[] {
  const seen = new Set<string>();
  const out: ModuleInfo[] = [];
  for (const entry of raw) {
    const key = text(entry.key);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    out.push({ key, name: text(entry.name) || humanizeKey(key), purpose: text(entry.purpose) });
  }
  return out;
}

export function parseRoles(raw: Scope["roles"]): RoleInfo[] {
  return raw
    .map((role) => ({ name: text(role.name), description: text(role.description) }))
    .filter((role) => role.name !== "");
}

export interface ModuleGroup {
  module: ModuleInfo;
  items: ScopeItem[];
}

/**
 * Features by module: the analyst's modules in its order, then any module only a feature names.
 * Features keep their proposal order; modules without features are left out.
 */
export function groupByModule(
  items: readonly ScopeItem[],
  modules: readonly ModuleInfo[],
): ModuleGroup[] {
  const groups = new Map<string, ModuleGroup>(
    modules.map((info) => [info.key, { module: info, items: [] }]),
  );
  for (const item of [...items].sort((a, b) => a.position - b.position)) {
    let group = groups.get(item.module_key);
    if (!group) {
      const name = humanizeKey(item.module_key) || "Other features";
      group = { module: { key: item.module_key, name, purpose: "" }, items: [] };
      groups.set(item.module_key, group);
    }
    group.items.push(item);
  }
  return [...groups.values()].filter((group) => group.items.length > 0);
}

export interface ReleaseGroup extends ReleaseTotal {
  modules: ModuleGroup[];
}

/**
 * An approved scope's selected features by release, then by module. Each release carries the
 * totals the API stored for it, computed the same way when it stored none.
 */
export function groupByRelease(
  items: readonly ScopeItem[],
  modules: readonly ModuleInfo[],
  stored: readonly ReleaseTotal[] = [],
): ReleaseGroup[] {
  const selected = items.filter((item) => item.selected);
  const computed = scopeTotals(selected, {}).releases;
  return computed.map((totals) => {
    const own = stored.find((r) => r.release === totals.release) ?? totals;
    const inRelease = selected.filter((item) => item.release_no === totals.release);
    return { ...own, release: totals.release, modules: groupByModule(inRelease, modules) };
  });
}

// ---------------------------------------------------------------- complex features: now or later

/**
 * The features that take the most work: a workflow across several screens or an integration
 * (size L), or an optional extra (AI assistance, integrations). The phase panel asks about these.
 */
export function isComplex(item: Pick<ScopeItem, "size" | "tier">): boolean {
  return item.size === "L" || item.tier === "extra";
}

/** Why a feature counts as complex, in a few words. */
export function complexityNote(item: Pick<ScopeItem, "size" | "tier">): string {
  if (item.size === "L" && item.tier === "extra") return "Large optional extra";
  if (item.size === "L") return "Large: several screens or an integration";
  return "Optional extra: AI, an integration or the like";
}

/** "the MVP, phase 1", "release 3". */
export function phaseName(phase: number): string {
  return phase === 1 ? "the MVP, phase 1" : `phase ${String(phase)}`;
}

export function inPhase(choice: Choice, phase: number): boolean {
  return choice.selected && choice.release === phase;
}

/**
 * Tick a feature to build it in this phase. Untick it to leave it for later: back where the
 * stored scope has it, or to the next release when the stored scope has it in this phase.
 */
export function phasePatch(item: ScopeItem, phase: number, include: boolean): Partial<Choice> {
  if (include) return { selected: true, release: phase };
  if (!item.selected) return { selected: false, release: item.release_no };
  if (item.release_no !== phase) return { selected: true, release: item.release_no };
  return { selected: true, release: Math.min(phase + 1, MAX_RELEASE) };
}

export interface PhaseGroup {
  /** `now`, `release-<n>` or `optional`. */
  key: string;
  label: string;
  items: ScopeItem[];
}

/**
 * The complex features of the releases not built yet, grouped by where the stored scope puts
 * them, so a row stays in its group while the person ticks it: this phase, each later release,
 * then the ones nobody selected. Releases before the phase are built and left out.
 */
export function phaseGroups(items: readonly ScopeItem[], phase: number): PhaseGroup[] {
  const complex = items.filter(isComplex).sort((a, b) => a.position - b.position);
  const now = complex.filter((item) => item.selected && item.release_no === phase);
  const later = new Map<number, ScopeItem[]>();
  for (const item of complex) {
    if (!item.selected || item.release_no <= phase) continue;
    later.set(item.release_no, [...(later.get(item.release_no) ?? []), item]);
  }
  const optional = complex.filter((item) => !item.selected);
  const groups: PhaseGroup[] = [];
  if (now.length > 0) {
    groups.push({ key: "now", label: `Planned for this phase (${phaseName(phase)})`, items: now });
  }
  for (const [release, entries] of [...later.entries()].sort((a, b) => a[0] - b[0])) {
    groups.push({
      key: `release-${String(release)}`,
      label: `Planned for release ${String(release)}`,
      items: entries,
    });
  }
  if (optional.length > 0) {
    groups.push({ key: "optional", label: "Optional, not selected", items: optional });
  }
  return groups;
}

/**
 * After approval: the features whose release the person changed on the page, as the body of
 * `POST /scope/{id}/releases`. A feature left unselected is not sent.
 */
export function releaseMoves(
  items: readonly ScopeItem[],
  choices: Choices,
): { id: string; release_no: number }[] {
  const moves: { id: string; release_no: number }[] = [];
  for (const item of items) {
    const choice = choiceOf(choices, item);
    if (!choice.selected) continue;
    if (item.selected && choice.release === item.release_no) continue;
    moves.push({ id: item.id, release_no: choice.release });
  }
  return moves;
}

// ---------------------------------------------------------------- filters

export type Tier = ScopeItem["tier"];
export type TierFilter = "all" | Tier;

export interface ScopeFilter {
  tier: TierFilter;
  q: string;
}

export const NO_FILTER: ScopeFilter = { tier: "all", q: "" };

export const TIER_FILTERS: readonly { id: TierFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "prd", label: "From PRD" },
  { id: "standard", label: "Standard" },
  { id: "extra", label: "Extras" },
];

/** Short labels for a feature's tier badge. */
export const TIER_LABEL: Partial<Record<string, string>> = {
  prd: "PRD",
  standard: "Standard",
  extra: "Extra",
};

/** Features of the chosen tier whose text holds every search word (title, story, criteria…). */
export function filterItems(
  items: readonly ScopeItem[],
  filter: ScopeFilter,
  modules: readonly ModuleInfo[],
): ScopeItem[] {
  const words = filter.q.toLowerCase().split(/\s+/).filter(Boolean);
  const names = new Map(modules.map((info) => [info.key, info.name]));
  return items.filter((item) => {
    if (filter.tier !== "all" && item.tier !== filter.tier) return false;
    if (words.length === 0) return true;
    const haystack = [
      item.title,
      item.story,
      item.description,
      item.rationale,
      ...item.acceptance,
      ...item.roles,
      names.get(item.module_key) ?? item.module_key,
    ]
      .join("\n")
      .toLowerCase();
    return words.every((word) => haystack.includes(word));
  });
}

export function tierCounts(items: readonly ScopeItem[]): Record<TierFilter, number> {
  const counts: Record<TierFilter, number> = { all: items.length, prd: 0, standard: 0, extra: 0 };
  for (const item of items) {
    if (Object.hasOwn(counts, item.tier)) counts[item.tier] += 1;
  }
  return counts;
}

// ---------------------------------------------------------------- state and wording

export type ScopeState = "none" | "proposing" | "proposed" | "approved" | "failed" | "other";

/** Which screen a scope shows. Clients tolerate unknown statuses (13 §1.1): they are `other`. */
export function scopeState(scope: Pick<Scope, "id" | "status">): ScopeState {
  if (scope.id === null) return "none";
  switch (scope.status) {
    case "proposing":
    case "proposed":
    case "approved":
    case "failed":
      return scope.status;
    default:
      return "other";
  }
}

/** Why a proposal failed, from the code the scope analyst stored (`aifp/agents/scope.py`). */
const FAILURES: Partial<Record<string, string>> = {
  no_input:
    "The project has no ingested documents and no description to read. Upload a PRD or describe the application, then try again.",
  budget_denied:
    "The project's AI budget has no room for the analysis. Raise the budget, then try again.",
  no_route_available:
    "No AI model is available for this analysis. Check the organization's model providers and routing.",
  no_provider:
    "No AI model could run the analysis. Check the organization's model providers and routing.",
  auth_error:
    "The AI provider rejected its credentials. Check the API key under Settings, Model providers.",
  provider_quota:
    "The AI provider account has no usage left. Raise its spend limit or add credits, then try again.",
  refused: "The model declined to propose the product.",
  invalid_request: "The AI provider rejected the request.",
};

export function failureText(error: string | null): string {
  if (!error) return "The analysis stopped without giving a reason.";
  if (error.startsWith("invalid_output")) {
    return "The model's answer could not be read as a product proposal. Trying again usually works.";
  }
  return FAILURES[error] ?? error;
}

/** `1 feature`, `3 features`. */
/**
 * The most features the platform proposes in one phase (the API's `max_phase_features`,
 * aifp.requirements.phases): a larger phase is split when the proposal is made. A person may still
 * put more in one; the page then says so next to the phase's count.
 */
export const MAX_PHASE_FEATURES = 25;

/** `12 features`, or `31 features (over 25)` for a phase larger than the platform proposes. */
export function phaseCount(features: number, cap: number = MAX_PHASE_FEATURES): string {
  const text = count(features, "feature");
  return features > cap ? `${text} (over ${String(cap)})` : text;
}

/** Why a phase this size is worth a second look, or null. */
export function phaseSizeNote(features: number, cap: number = MAX_PHASE_FEATURES): string | null {
  return features > cap
    ? `More than the ${String(cap)} features the platform proposes per phase: a phase this large ` +
        "is one long build; consider moving some features to a later phase."
    : null;
}

export function count(n: number, noun: string): string {
  return `${String(n)} ${n === 1 ? noun : `${noun}s`}`;
}

/** `2 features · ~3 tasks · ~$3.50`: a release's (or the whole selection's) rough size. */
export function summaryLine(totals: Pick<ReleaseTotal, "features" | "tasks" | "costUsd">): string {
  return `${count(totals.features, "feature")} · ~${count(totals.tasks, "task")} · ~${formatUsdNumber(totals.costUsd)}`;
}

import { describe, expect, it } from "vitest";

import type { ScopeItem } from "@/features/scope/queries";
import {
  approvalChoices,
  count,
  effort,
  failureText,
  filterItems,
  groupByModule,
  groupByRelease,
  initialChoices,
  isComplex,
  NO_FILTER,
  parseModules,
  parseReleases,
  parseRoles,
  phaseGroups,
  phasePatch,
  priorityOptions,
  releaseLabel,
  releaseMoves,
  releaseOptions,
  scopeState,
  scopeTotals,
  selectionOf,
  summaryLine,
  tierCounts,
  withChoice,
  withSelection,
} from "@/features/scope/scope-totals";

function item(id: string, extra: Partial<ScopeItem> = {}): ScopeItem {
  return {
    id,
    position: 1,
    module_key: "catalog",
    title: `Feature ${id}`,
    story: "",
    description: "",
    roles: [],
    acceptance: [],
    tier: "prd",
    priority: "must",
    size: "M",
    rationale: "",
    sources: 0,
    selected: true,
    release_no: 1,
    requirement_id: null,
    ...extra,
  };
}

const MODULES = [
  { key: "catalog", name: "Catalog", purpose: "Products customers browse" },
  { key: "billing", name: "Billing", purpose: "Invoices and refunds" },
  { key: "reports", name: "Reports", purpose: "" },
];

describe("complex features: now or later", () => {
  const MVP_WORKFLOW = item("a", { position: 1, size: "L", release_no: 1 });
  const LATER_WORKFLOW = item("b", { position: 2, size: "L", release_no: 2 });
  const AI_EXTRA = item("c", { position: 3, tier: "extra", selected: false, release_no: 4 });
  const SMALL = item("d", { position: 4, size: "S", release_no: 2 });
  const LAST = item("e", { position: 5, size: "L", release_no: 3 });

  it("counts large features and optional extras as complex", () => {
    expect([MVP_WORKFLOW, LATER_WORKFLOW, AI_EXTRA, SMALL].map(isComplex)).toEqual([
      true,
      true,
      true,
      false,
    ]);
  });

  it("groups them by where the stored scope puts them, leaving built releases out", () => {
    const items = [LAST, AI_EXTRA, SMALL, LATER_WORKFLOW, MVP_WORKFLOW];
    expect(phaseGroups(items, 1).map((g) => [g.label, g.items.map((i) => i.id)])).toEqual([
      ["Planned for this phase (the MVP, release 1)", ["a"]],
      ["Planned for release 2", ["b"]],
      ["Planned for release 3", ["e"]],
      ["Optional, not selected", ["c"]],
    ]);
    // Release 1 is built: the next phase is release 2, and release 1's features are left out.
    expect(phaseGroups(items, 2).map((g) => [g.key, g.items.map((i) => i.id)])).toEqual([
      ["now", ["b"]],
      ["release-3", ["e"]],
      ["optional", ["c"]],
    ]);
    expect(phaseGroups([SMALL], 1)).toEqual([]);
  });

  it("ticks a feature into the phase and unticks it back where it was planned", () => {
    expect(phasePatch(LATER_WORKFLOW, 1, true)).toEqual({ selected: true, release: 1 });
    expect(phasePatch(LATER_WORKFLOW, 1, false)).toEqual({ selected: true, release: 2 });
    expect(phasePatch(AI_EXTRA, 1, false)).toEqual({ selected: false, release: 4 });
    // Planned for this phase: unticked, it waits for the next release.
    expect(phasePatch(MVP_WORKFLOW, 1, false)).toEqual({ selected: true, release: 2 });
  });

  it("sends only the features whose release changed, never an unselected one", () => {
    const items = [MVP_WORKFLOW, LATER_WORKFLOW, AI_EXTRA];
    let choices = withChoice(initialChoices(items), LATER_WORKFLOW, { release: 1 });
    choices = withChoice(choices, AI_EXTRA, { selected: true, release: 2 });
    choices = withChoice(choices, MVP_WORKFLOW, { priority: "could" });
    expect(releaseMoves(items, choices)).toEqual([
      { id: "b", release_no: 1 },
      { id: "c", release_no: 2 },
    ]);
    expect(releaseMoves(items, initialChoices(items))).toEqual([]);
  });
});

describe("effort and totals", () => {
  it("uses the API's tasks and dollars per size, an unknown size counting as M", () => {
    expect(effort("S")).toEqual({ tasks: 1, costUsd: 1 });
    expect(effort("M")).toEqual({ tasks: 2, costUsd: 2.5 });
    expect(effort("L")).toEqual({ tasks: 4, costUsd: 6 });
    expect(effort("XL")).toEqual({ tasks: 2, costUsd: 2.5 });
  });

  it("adds up the selected features per release, releases in order", () => {
    const items = [
      item("a", { size: "S", release_no: 1 }),
      item("b", { size: "M", release_no: 1 }),
      item("c", { size: "L", release_no: 2 }),
      item("d", { size: "L", release_no: 1, selected: false }),
    ];
    expect(scopeTotals(items, initialChoices(items))).toEqual({
      releases: [
        { release: 1, features: 2, tasks: 3, costUsd: 3.5 },
        { release: 2, features: 1, tasks: 4, costUsd: 6 },
      ],
      features: 3,
      tasks: 7,
      costUsd: 9.5,
    });
    // The local choice wins over what the API stored: d joins release 3.
    const choices = withChoice(initialChoices(items), items[3] ?? item("d"), {
      selected: true,
      release: 3,
    });
    expect(scopeTotals(items, choices).releases.map((r) => r.release)).toEqual([1, 2, 3]);
    expect(scopeTotals(items, choices)).toMatchObject({ features: 4, tasks: 11, costUsd: 15.5 });
    expect(scopeTotals([], {})).toEqual({ releases: [], features: 0, tasks: 0, costUsd: 0 });
  });

  it("words a release's size", () => {
    expect(summaryLine({ features: 2, tasks: 3, costUsd: 3.5 })).toBe(
      "2 features · ~3 tasks · ~$3.50",
    );
    expect(summaryLine({ features: 1, tasks: 1, costUsd: 1 })).toBe("1 feature · ~1 task · ~$1.00");
    expect(count(0, "feature")).toBe("0 features");
  });

  it("reads the totals the API stored, tolerating odd values", () => {
    expect(
      parseReleases({
        "3": { features: 1, tasks: 2, cost_usd: "2.50" },
        "1": { features: 2, tasks: 3, cost_usd: 3.5 },
        x: { features: 9 },
        "0": { features: 9 },
        "2": { features: "many" },
      }),
    ).toEqual([
      { release: 1, features: 2, tasks: 3, costUsd: 3.5 },
      { release: 2, features: 0, tasks: 0, costUsd: 0 },
      { release: 3, features: 1, tasks: 2, costUsd: 2.5 },
    ]);
  });
});

describe("choices", () => {
  const items = [
    item("a", { module_key: "billing", selected: false, release_no: 2, priority: "should" }),
    item("b", { module_key: "billing", selected: false, release_no: 3, priority: "wont" }),
    item("c", { selected: true }),
  ];

  it("start from what the API stored", () => {
    expect(initialChoices(items)).toEqual({
      a: { selected: false, priority: "should", release: 2 },
      b: { selected: false, priority: "wont", release: 3 },
      c: { selected: true, priority: "must", release: 1 },
    });
  });

  it("select or unselect a whole module and report its state", () => {
    const billing = items.slice(0, 2);
    let choices = initialChoices(items);
    expect(selectionOf(billing, choices)).toEqual({ selected: 0, total: 2, state: "none" });
    choices = withChoice(choices, items[0] ?? item("a"), { selected: true });
    expect(selectionOf(billing, choices).state).toBe("some");
    choices = withSelection(choices, billing, true);
    expect(selectionOf(billing, choices)).toEqual({ selected: 2, total: 2, state: "all" });
    // Their priority and release are kept.
    expect(choices.b).toEqual({ selected: true, priority: "wont", release: 3 });
    choices = withSelection(choices, billing, false);
    expect(selectionOf(billing, choices).state).toBe("none");
    expect(selectionOf([], choices).state).toBe("none");
  });

  it("send every feature's local state for approval", () => {
    let choices = initialChoices([...items, item("d", { priority: "urgent" })]);
    choices = withChoice(choices, items[0] ?? item("a"), { selected: true, release: 1 });
    expect(approvalChoices([...items, item("d", { priority: "urgent" })], choices)).toEqual([
      { id: "a", selected: true, priority: "should", release_no: 1 },
      { id: "b", selected: false, priority: "wont", release_no: 3 },
      { id: "c", selected: true, priority: "must", release_no: 1 },
      // A priority the API would refuse is left as it is (null keeps the stored one).
      { id: "d", selected: true, priority: null, release_no: 1 },
    ]);
  });
});

describe("modules, grouping and filters", () => {
  it("reads modules and roles field by field", () => {
    expect(
      parseModules([
        { key: "catalog", name: "Catalog", purpose: "Products" },
        { key: "catalog", name: "Duplicate" },
        { name: "No key" },
        { key: "order_tracking", name: "  ", purpose: 4 },
      ]),
    ).toEqual([
      { key: "catalog", name: "Catalog", purpose: "Products" },
      { key: "order_tracking", name: "Order tracking", purpose: "" },
    ]);
    expect(
      parseRoles([{ name: "Customer", description: "Buys" }, { description: "Nameless" }]),
    ).toEqual([{ name: "Customer", description: "Buys" }]);
  });

  it("groups features by module in the analyst's order, unknown modules last", () => {
    const groups = groupByModule(
      [
        item("late", { module_key: "billing", position: 9 }),
        item("early", { module_key: "billing", position: 2 }),
        item("orphan", { module_key: "audit_log", position: 1 }),
        item("browse", { module_key: "catalog", position: 5 }),
      ],
      MODULES,
    );
    expect(groups.map((g) => g.module.name)).toEqual(["Catalog", "Billing", "Audit log"]);
    expect(groups[1]?.items.map((i) => i.id)).toEqual(["early", "late"]);
  });

  it("filters by tier and by every search word, across story, criteria and module", () => {
    const items = [
      item("browse", { title: "Browse products", tier: "prd" }),
      item("invoice", {
        title: "Invoices",
        tier: "standard",
        module_key: "billing",
        acceptance: ["A PDF can be downloaded"],
      }),
      item("assistant", {
        title: "Shopping assistant",
        tier: "extra",
        story: "As a shopper, I want suggestions",
      }),
    ];
    expect(filterItems(items, NO_FILTER, MODULES)).toHaveLength(3);
    expect(filterItems(items, { tier: "standard", q: "" }, MODULES).map((i) => i.id)).toEqual([
      "invoice",
    ]);
    expect(filterItems(items, { tier: "all", q: "billing pdf" }, MODULES).map((i) => i.id)).toEqual(
      ["invoice"],
    );
    expect(filterItems(items, { tier: "all", q: "SHOPPER" }, MODULES).map((i) => i.id)).toEqual([
      "assistant",
    ]);
    expect(filterItems(items, { tier: "prd", q: "pdf" }, MODULES)).toEqual([]);
    expect(tierCounts(items)).toEqual({ all: 3, prd: 1, standard: 1, extra: 1 });
  });

  it("groups an approved scope by release then module, with the stored totals", () => {
    const items = [
      item("a", { release_no: 2, module_key: "billing", size: "S" }),
      item("b", { release_no: 1, size: "L" }),
      item("c", { release_no: 1, selected: false }),
    ];
    // What the API stored wins (its estimate may differ from the client's sizes).
    const groups = groupByRelease(items, MODULES, [
      { release: 1, features: 1, tasks: 5, costUsd: 7.25 },
    ]);
    expect(groups.map((g) => g.release)).toEqual([1, 2]);
    expect(groups[0]).toMatchObject({ features: 1, tasks: 5, costUsd: 7.25 });
    // No stored totals for release 2: computed the same way.
    expect(groups[1]).toMatchObject({ features: 1, tasks: 1, costUsd: 1 });
    expect(groups[1]?.modules.map((g) => g.module.key)).toEqual(["billing"]);
  });
});

describe("labels and states", () => {
  it("names releases and offers 1 to 5, or up to a later release", () => {
    expect(releaseLabel(1)).toBe("Release 1 (MVP)");
    expect(releaseLabel(3)).toBe("Release 3");
    expect(releaseOptions(2)).toEqual([1, 2, 3, 4, 5]);
    expect(releaseOptions(7)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(releaseOptions(12)).toHaveLength(9);
  });

  it("offers must, should and could, keeping another stored priority", () => {
    expect(priorityOptions("should")).toEqual(["must", "should", "could"]);
    expect(priorityOptions("wont")).toEqual(["must", "should", "could", "wont"]);
  });

  it("maps a scope to its screen, unknown statuses included", () => {
    expect(scopeState({ id: null, status: null })).toBe("none");
    expect(scopeState({ id: "s", status: "proposing" })).toBe("proposing");
    expect(scopeState({ id: "s", status: "proposed" })).toBe("proposed");
    expect(scopeState({ id: "s", status: "approved" })).toBe("approved");
    expect(scopeState({ id: "s", status: "failed" })).toBe("failed");
    expect(scopeState({ id: "s", status: "superseded" })).toBe("other");
    expect(scopeState({ id: "s", status: null })).toBe("other");
  });

  it("explains why a proposal failed", () => {
    expect(failureText("no_input")).toMatch(/no ingested documents/);
    expect(failureText("budget_denied")).toMatch(/budget/);
    expect(failureText("invalid_output: the proposal has no usable features")).toMatch(
      /could not be read/,
    );
    expect(failureText("something_new")).toBe("something_new");
    expect(failureText(null)).toMatch(/without giving a reason/);
  });
});

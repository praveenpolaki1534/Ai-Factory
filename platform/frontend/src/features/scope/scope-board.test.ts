import { describe, expect, it } from "vitest";

import type { ScopeItem } from "@/features/scope/queries";
import {
  boardColumns,
  filterBoard,
  moveBlocked,
  movePatch,
  NO_BOARD_FILTER,
  NOT_PLANNED,
} from "@/features/scope/scope-board";
import { choiceOf, initialChoices, MAX_RELEASE, withChoice } from "@/features/scope/scope-totals";

function item(id: string, extra: Partial<ScopeItem> = {}): ScopeItem {
  return {
    id,
    position: 1,
    module_key: "courses",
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
  { key: "courses", name: "Courses", purpose: "" },
  { key: "exams", name: "Exams", purpose: "" },
];
const A = item("a", { position: 2, module_key: "exams" });
const B = item("b", { position: 1 });
const C = item("c", { position: 3, release_no: 2, size: "L" });
const D = item("d", { position: 4, selected: false, release_no: 3, tier: "extra", size: "S" });
const E = item("e", { position: 5, release_no: 6 });

describe("the release board", () => {
  it("has a column per release, one empty to plan into, then the features nobody planned", () => {
    const columns = boardColumns([A, B, C, D], initialChoices([A, B, C, D]), MODULES);
    expect(columns.map((c) => [c.key, c.title, c.items.map((i) => i.id)])).toEqual([
      [1, "Release 1 (MVP)", ["b", "a"]], // the analyst's module order, then position
      [2, "Release 2", ["c"]],
      [3, "Release 3", []],
      [NOT_PLANNED, "Not planned", ["d"]],
    ]);
    expect(columns[0]).toMatchObject({ features: 2, tasks: 4, costUsd: 5 });
    // A later release in use adds the columns up to it and one more; a built release is locked.
    const later = boardColumns([A, E], initialChoices([A, E]), MODULES, NO_BOARD_FILTER, 1);
    expect(later.map((c) => c.key)).toEqual([1, 2, 3, 4, 5, 6, 7, NOT_PLANNED]);
    expect(later.map((c) => c.locked)).toEqual([true, ...Array<boolean>(7).fill(false)]);
    // Never past the last release the API accepts.
    const last = item("z", { release_no: MAX_RELEASE });
    expect(boardColumns([last], initialChoices([last]), MODULES).at(-2)?.key).toBe(MAX_RELEASE);
    // Before anything is planned: the MVP and the two releases after it.
    expect(boardColumns([D], initialChoices([D]), MODULES).map((c) => c.key)).toEqual([
      1,
      2,
      3,
      NOT_PLANNED,
    ]);
  });

  it("filters the cards but keeps each column's totals whole", () => {
    const items = [A, B, C, D];
    const filter = { ...NO_BOARD_FILTER, complexOnly: true };
    expect(filterBoard(items, filter, MODULES).map((i) => i.id)).toEqual(["c", "d"]);
    const [mvp, second] = boardColumns(items, initialChoices(items), MODULES, filter);
    expect([mvp?.items.length, mvp?.features, second?.items.length]).toEqual([0, 2, 1]);
    const exams = { ...NO_BOARD_FILTER, module: "exams" };
    expect(filterBoard(items, exams, MODULES).map((i) => i.id)).toEqual(["a"]);
  });

  it("moves freely before approval, and only between open releases after it", () => {
    const choices = initialChoices([B, C, D]);
    const before = { approved: false, lockedThrough: 0 };
    expect(moveBlocked(B, choiceOf(choices, B), NOT_PLANNED, before)).toBeNull();
    expect(moveBlocked(B, choiceOf(choices, B), 1, before)).toBe("It is already there");

    const after = { approved: true, lockedThrough: 1 };
    expect(moveBlocked(B, choiceOf(choices, B), 2, after)).toBe(
      "Release 1 is built or being built",
    );
    expect(moveBlocked(C, choiceOf(choices, C), 1, after)).toBe(
      "Release 1 is built or being built",
    );
    expect(moveBlocked(C, choiceOf(choices, C), NOT_PLANNED, after)).toMatch(
      /An approved feature stays in the plan/,
    );
    expect(moveBlocked(C, choiceOf(choices, C), 3, after)).toBeNull();
    // A feature that was left out can join an open release, and leave it again before saving.
    expect(moveBlocked(D, choiceOf(choices, D), 2, after)).toBeNull();
    const moved = withChoice(choices, D, movePatch(2));
    expect(moveBlocked(D, choiceOf(moved, D), NOT_PLANNED, after)).toBeNull();
  });

  it("turns a column into the choice that puts a feature there", () => {
    expect(movePatch(3)).toEqual({ selected: true, release: 3 });
    expect(movePatch(NOT_PLANNED)).toEqual({ selected: false });
  });
});

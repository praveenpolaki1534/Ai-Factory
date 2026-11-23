import type { StageScreen } from "@/features/brand/StylePreview";

/** What the preview stage shows: one of the style's screens or the sign-in page. */
export type StageView = StageScreen | "signin";

export const STAGE_VIEWS: readonly (readonly [StageView, string])[] = [
  ["dashboard", "Dashboard"],
  ["board", "Board"],
  ["form", "Form"],
  ["signin", "Sign-in"],
];

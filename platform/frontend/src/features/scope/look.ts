/**
 * The look chosen while approving a scope (the Scope page's second step): the UI style and theme
 * the whole application is built in, kept on the page and saved only when the scope is approved.
 */
import type { Brand, BrandChange, StyleInfo, ThemeInfo } from "@/features/brand/queries";

/** The steps of approving a proposed scope: what to build, then how it looks. */
export type ScopeStep = "features" | "look";

/** The look being chosen, saved only when the scope is approved. */
export interface LookDraft {
  themeKey: string;
  styleKey: string;
}

/** The catalog of UI styles; an API from before UI styles serves none. */
export function styleCatalog(brand: Brand): readonly StyleInfo[] {
  return Array.isArray(brand.styles) ? brand.styles : [];
}

/** The project's current look: where the choice starts (the platform's suggestion until chosen). */
export function lookOf(brand: Brand): LookDraft {
  return { themeKey: brand.theme_key, styleKey: brand.style_key };
}

/**
 * What approval saves: the theme and the UI style, both marked as chosen by the person. A new
 * theme comes with its own colours, so colours set on the Look and feel page are set aside then,
 * as picking a theme there does.
 */
export function lookChange(brand: Brand, draft: LookDraft): BrandChange {
  const change: BrandChange = { theme_key: draft.themeKey };
  if (styleCatalog(brand).length > 0) change.style_key = draft.styleKey;
  if (brand.colors !== null && draft.themeKey !== brand.theme_key) change.colors = null;
  return change;
}

/** "Bento Grid, Royal Scholar theme": the look in a few words. */
export function lookSummary(brand: Brand, draft: LookDraft): string {
  const theme = brand.themes.find((t) => t.key === draft.themeKey)?.name ?? "the suggested";
  const style = styleCatalog(brand).find((s) => s.key === draft.styleKey)?.name;
  return style ? `${style}, ${theme} theme` : `${theme} theme`;
}

/** The theme the preview wears: the project's own (its colours included) or the one picked now. */
export function shownTheme(brand: Brand, draft: LookDraft): ThemeInfo {
  if (draft.themeKey === brand.theme_key) return brand.effective;
  return brand.themes.find((t) => t.key === draft.themeKey) ?? brand.effective;
}

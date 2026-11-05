/**
 * Light / dark / system theme (FR-UI-11). The choice is persisted per browser and applied as
 * `data-theme` on <html>; "system" removes the attribute so `prefers-color-scheme` decides.
 */
export type ThemeChoice = "light" | "dark" | "system";

const STORAGE_KEY = "aifp.theme";

export function readTheme(): ThemeChoice {
  try {
    const value = window.localStorage.getItem(STORAGE_KEY);
    return value === "light" || value === "dark" ? value : "system";
  } catch {
    return "system"; // storage blocked (private mode, policies)
  }
}

export function applyTheme(choice: ThemeChoice, root: HTMLElement = document.documentElement) {
  if (choice === "system") {
    root.removeAttribute("data-theme");
  } else {
    root.setAttribute("data-theme", choice);
  }
  try {
    if (choice === "system") window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, choice);
  } catch {
    // the theme still applies for this page view
  }
}

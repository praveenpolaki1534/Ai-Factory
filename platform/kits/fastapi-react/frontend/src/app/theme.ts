import { DEFAULT_MODE } from './config';

export type Theme = 'light' | 'dark';
/** What the person chose (Account > Preferences): a theme, or the device's. */
export type ThemePreference = Theme | 'system';
export type Density = 'comfortable' | 'compact';
const KEY = '__APP_SLUG__.theme';
const DENSITY_KEY = '__APP_SLUG__.density';

/** The device's light or dark setting. */
export function systemTheme(): Theme {
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function resolveTheme(preference: ThemePreference): Theme {
  return preference === 'system' ? systemTheme() : preference;
}

/** The person's choice, else the theme's default appearance, else the system's. */
export function storedTheme(): Theme {
  try {
    const value = window.localStorage.getItem(KEY);
    if (value === 'light' || value === 'dark') return value;
  } catch {
    // storage blocked: fall through to the default
  }
  if (DEFAULT_MODE !== 'system') return DEFAULT_MODE;
  return systemTheme();
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    window.localStorage.setItem(KEY, theme);
  } catch {
    // storage blocked: the choice lasts for this page only
  }
}

/** The density this browser last used, so the first paint already has it. */
export function storedDensity(): Density {
  try {
    return window.localStorage.getItem(DENSITY_KEY) === 'compact' ? 'compact' : 'comfortable';
  } catch {
    return 'comfortable';
  }
}

/** Compact density tightens the control heights, rows and gaps (tokens.css). */
export function applyDensity(density: Density): void {
  if (density === 'compact') document.documentElement.dataset.density = 'compact';
  else delete document.documentElement.dataset.density;
  try {
    window.localStorage.setItem(DENSITY_KEY, density);
  } catch {
    // storage blocked
  }
}

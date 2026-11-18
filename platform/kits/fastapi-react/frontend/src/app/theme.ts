import { DEFAULT_MODE } from './config';

export type Theme = 'light' | 'dark';
const KEY = '__APP_SLUG__.theme';

/** The person's choice, else the theme's default appearance, else the system's. */
export function storedTheme(): Theme {
  try {
    const value = window.localStorage.getItem(KEY);
    if (value === 'light' || value === 'dark') return value;
  } catch {
    // storage blocked: fall through to the default
  }
  if (DEFAULT_MODE !== 'system') return DEFAULT_MODE;
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    window.localStorage.setItem(KEY, theme);
  } catch {
    // storage blocked: the choice lasts for this page only
  }
}

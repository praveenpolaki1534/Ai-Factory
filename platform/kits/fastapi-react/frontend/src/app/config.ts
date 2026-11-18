// The application's name, logo and user roles (the roles match app/core/roles.py on the backend).
export const APP_NAME = '__APP_NAME__';
export const APP_TAGLINE = '__APP_TAGLINE__';
/** The logo under public/ (the sidebar and the sign-in page show it; favicon.svg is the tab icon). */
export const APP_LOGO = '__APP_LOGO__';
/** What the sign-in page says beside the form: the product's main capabilities. */
export const APP_HIGHLIGHTS: readonly string[] = __APP_HIGHLIGHTS__;
const MODES = ['light', 'dark', 'system'] as const;
type Mode = (typeof MODES)[number];

function mode(value: string): Mode {
  return (MODES as readonly string[]).includes(value) ? (value as Mode) : 'system';
}

/** The appearance a first visit starts in, until the person picks one with the theme switch. */
export const DEFAULT_MODE: Mode = mode('__DEFAULT_MODE__');
export const ROLES: readonly string[] = __ROLES_TS__;
export const ADMIN = 'admin';
export const DEFAULT_ROLE = '__DEFAULT_ROLE__';

/** "teaching_assistant" -> "Teaching assistant". */
export function roleLabel(role: string): string {
  const words = role.replace(/_/g, ' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

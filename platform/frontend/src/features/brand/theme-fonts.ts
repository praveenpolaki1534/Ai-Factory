/**
 * The themes' fonts (`aifp/brand/themes.py`) and the pairings a person can choose
 * (`aifp/brand/custom.py`), self-hosted from npm like the generated applications load them.
 * Each family is fetched only when a preview shows it.
 */
const LOADERS: Partial<Record<string, () => Promise<unknown>>> = {
  "Inter Variable": () => import("@fontsource-variable/inter"),
  "IBM Plex Sans Variable": () => import("@fontsource-variable/ibm-plex-sans"),
  "Plus Jakarta Sans Variable": () => import("@fontsource-variable/plus-jakarta-sans"),
  "Manrope Variable": () => import("@fontsource-variable/manrope"),
  "Fraunces Variable": () => import("@fontsource-variable/fraunces"),
  "DM Sans Variable": () => import("@fontsource-variable/dm-sans"),
  "Space Grotesk Variable": () => import("@fontsource-variable/space-grotesk"),
  "Source Serif 4 Variable": () => import("@fontsource-variable/source-serif-4"),
  "Lexend Variable": () => import("@fontsource-variable/lexend"),
  "Figtree Variable": () => import("@fontsource-variable/figtree"),
  "DM Serif Display": () => import("@fontsource/dm-serif-display"),
  "Rubik Variable": () => import("@fontsource-variable/rubik"),
};

const loading = new Map<string, Promise<unknown>>();

/** Load the families once each; an unknown family falls back to the stack's next font. */
export function loadFonts(families: Iterable<string>): Promise<unknown> {
  const pending: Promise<unknown>[] = [];
  for (const family of families) {
    const loader = LOADERS[family];
    if (!loader) continue;
    let promise = loading.get(family);
    if (!promise) {
      promise = loader().catch(() => undefined); // a missing font never breaks the page
      loading.set(family, promise);
    }
    pending.push(promise);
  }
  return Promise.all(pending);
}

const SANS = "system-ui, -apple-system, 'Segoe UI', Roboto, Arial, sans-serif";
const SERIF = "Georgia, Cambria, 'Times New Roman', serif";

/** The CSS font stack the generated application uses for a family. */
export function fontStack(font: { family: string; serif: boolean }): string {
  return `'${font.family}', ${font.serif ? SERIF : SANS}`;
}

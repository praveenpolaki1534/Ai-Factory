import type { CSSProperties } from "react";

import { type Mode, paletteOf } from "@/features/brand/palette";
import type { Palette, ThemeInfo } from "@/features/brand/queries";
import { fontStack } from "@/features/brand/theme-fonts";

/** The kit's theme tokens (`aifp/brand/themes.py`, `css`) for a theme in one mode. */
export function themeVars(theme: ThemeInfo, mode: Mode): CSSProperties {
  const p: Palette = paletteOf(theme, mode);
  const vars: Record<string, string> = {
    "--font-sans": fontStack(theme.body),
    "--font-heading": fontStack(theme.heading),
    "--radius-sm": `${String(Math.max(2, Math.round(theme.radius * 0.6)))}px`,
    "--radius": `${String(theme.radius)}px`,
    "--radius-lg": `${String(Math.round(theme.radius * 1.4))}px`,
  };
  for (const [name, value] of Object.entries(p)) {
    if (name.startsWith("hero_") || name === "on_hero") continue;
    const token = name.replaceAll("_", "-");
    vars[name.startsWith("sidebar_") ? `--${token}` : `--color-${token}`] = value;
  }
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(p.primary.slice(i, i + 2), 16));
  vars["--gradient-brand"] = `linear-gradient(135deg, ${p.primary}, ${p.primary_hover})`;
  vars["--gradient-hero"] = `linear-gradient(160deg, ${p.hero_from}, ${p.hero_to})`;
  vars["--color-on-hero"] = p.on_hero;
  vars["--focus"] = `0 0 0 3px rgba(${String(r)}, ${String(g)}, ${String(b)}, 0.35)`;
  return vars;
}

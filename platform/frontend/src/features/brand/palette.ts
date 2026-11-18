import type { Palette, ThemeInfo } from "@/features/brand/queries";

export type Mode = "light" | "dark";

export function paletteOf(theme: ThemeInfo, mode: Mode): Palette {
  return mode === "dark" ? theme.dark : theme.light;
}

/** The same rule as the monogram the platform draws (`aifp/brand/look.py`). */
export function initials(name: string): string {
  const words = name.match(/[\p{L}\p{N}]+/gu) ?? [];
  const first = words[0];
  if (!first) return "A";
  const last = words.length > 1 ? (words[words.length - 1] ?? "") : "";
  return (first.charAt(0) + last.charAt(0)).toUpperCase();
}

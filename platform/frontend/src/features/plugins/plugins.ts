/** Reading the organization plugins API's answers, and a pasted manifest (see PluginsPage). */
import type { Schemas } from "@/api/http";

type Plugin = Schemas["PluginOut"];

export type ParsedManifest =
  { ok: true; manifest: Record<string, unknown> } | { ok: false; error: string };

/** The pasted manifest as a JSON object; the server validates everything else. */
export function parseManifest(text: string): ParsedManifest {
  if (!text.trim()) return { ok: false, error: "Paste the manifest" };
  try {
    const value: unknown = JSON.parse(text);
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      return { ok: false, error: "The manifest is a JSON object" };
    }
    return { ok: true, manifest: value as Record<string, unknown> };
  } catch (error) {
    return { ok: false, error: `Not valid JSON: ${(error as Error).message}` };
  }
}

/** The remote MCP server a version names, if any. */
export function mcpServerOf(plugin: Plugin): string | null {
  const server = plugin.manifest.mcp;
  if (typeof server !== "object" || server === null) return null;
  const url = (server as { url?: unknown }).url;
  return typeof url === "string" ? url : null;
}

/** Versions grouped by plugin name, the newest first in each. */
export function groupPlugins(items: Plugin[]): { name: string; versions: Plugin[] }[] {
  const groups = new Map<string, Plugin[]>();
  for (const item of items) groups.set(item.name, [...(groups.get(item.name) ?? []), item]);
  return [...groups.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, versions]) => ({
      name,
      versions: [...versions].sort((a, b) => b.version - a.version),
    }));
}

export interface PluginGroup {
  name: string;
  versions: Plugin[];
}

/** The version a plugin's card speaks for: the one agents use now, else the newest. */
export function currentVersion(group: PluginGroup): Plugin {
  const current = group.versions.find((v) => v.status === "active") ?? group.versions[0];
  if (!current) throw new Error(`plugin ${group.name} has no versions`);
  return current;
}

/** Two letters and a hue for a name's tile, the same every time for the same name. */
export function tileOf(name: string): { initials: string; hue: number } {
  const words = name.split(/[^a-zA-Z0-9]+/).filter(Boolean);
  const letters =
    words.length > 1
      ? `${words[0]?.[0] ?? ""}${words[1]?.[0] ?? ""}`
      : (words[0] ?? "?").slice(0, 2);
  let hash = 0;
  for (const char of name) hash = (hash * 31 + char.charCodeAt(0)) % 360;
  return { initials: letters.charAt(0).toUpperCase() + letters.slice(1).toLowerCase(), hue: hash };
}

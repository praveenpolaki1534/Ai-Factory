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

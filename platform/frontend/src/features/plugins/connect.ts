/**
 * The connect wizard's logic, apart from its screens (see ConnectWizard): what a discovery
 * allows, the roles chosen first, the manifest an install sends, and the API's typed errors.
 */
import { ApiProblem, type Schemas } from "@/api/http";

/** The message the sign-in return page posts to the window that opened it. */
export const SIGN_IN_MESSAGE = "aifp:plugin-sign-in";

export type Discovery = Schemas["PluginDiscoverOut"];
export type DiscoveredTool = Schemas["DiscoveredToolOut"];

/** The roles that use tools most: chosen at first where the platform has them. */
const FIRST_ROLES = ["backend_dev", "frontend_dev", "integrator", "testing"];

export function defaultRoles(roles: readonly string[]): string[] {
  const picked = FIRST_ROLES.filter((role) => roles.includes(role));
  return picked.length > 0 ? picked : roles.slice(0, 1);
}

/** The tools ticked at first: every one that can be offered, up to the limit. */
export function defaultTools(discovery: Discovery): string[] {
  return discovery.tools
    .filter((tool) => tool.offerable)
    .slice(0, discovery.max_tools)
    .map((tool) => tool.name);
}

export interface InstallChoice {
  pluginId: string;
  url: string;
  description: string;
  roles: string[];
  tools: string[];
  server: Discovery["server"];
}

/** The manifest an install sends: the server, the roles that get it and the tools allowed. */
export function manifestOf(choice: InstallChoice): Record<string, unknown> {
  return {
    name: choice.pluginId,
    version: choice.server.version || "1",
    description: choice.description.slice(0, 2000),
    mcp: { url: choice.url.trim(), roles: choice.roles, tools: choice.tools },
  };
}

/** The ``type`` of the API's field error for ``field`` (``auth_required``, ...), if any. */
export function fieldErrorType(error: unknown, field: string): string | null {
  if (!(error instanceof ApiProblem)) return null;
  const found = (error.problem?.errors ?? []).find(
    (item) => String(item.loc[item.loc.length - 1] ?? "") === field,
  );
  return found ? found.type : null;
}

/** What the scan says about a tool, as a badge. */
export function toolBadge(tool: DiscoveredTool): { tone: "ok" | "warn" | "fail"; label: string } {
  if (!tool.offerable)
    return { tone: "fail", label: tool.problem ? "Cannot be offered" : "Blocked" };
  if (tool.verdict === "warning") return { tone: "warn", label: "Warning" };
  return { tone: "ok", label: "Clean" };
}

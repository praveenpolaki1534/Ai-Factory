/**
 * The connect wizard's catalog: well-known remote MCP servers (streamable HTTP) whose official
 * endpoints were checked against their vendors' documentation, plus "Any MCP server". A preset
 * only fills the form in; the connection is tested for real (POST …/plugins/discover) and every
 * value stays editable. Servers that offer only SSE are left out: the platform's MCP client
 * speaks streamable HTTP.
 *
 * Tiles show the vendor's own mark from simple-icons (CC0) where it has one; Slack (removed at
 * Slack's request), Context7 and DeepWiki keep a tile of their initials.
 */
import {
  siAtlassian,
  siCloudflare,
  siFigma,
  siGithub,
  siHuggingface,
  siLinear,
  siModelcontextprotocol,
  siNotion,
  siSentry,
  siStripe,
  siSupabase,
  siVercel,
} from "simple-icons";

export type ConnectorCategory = "dev" | "tracking" | "docs" | "design" | "chat" | "payments";

/** How a connector's requests are authorized: signing in (OAuth), a pasted key, or nothing. */
export type AuthKind = "oauth" | "api_key" | "none";

export interface Connector {
  id: string;
  name: string;
  category: ConnectorCategory;
  /** The server's streamable HTTP endpoint; empty for "Any MCP server". */
  url: string;
  /** The ways it accepts, the usual one first. */
  auth: AuthKind[];
  /** What to paste for an API key, where the vendor issues one. */
  keyHint?: string;
  /** One line on what agents get from it. */
  summary: string;
  /** The vendor's colour: its logo's, or its initials' tile where it has no logo. */
  color: string;
  /** The vendor's mark: an SVG path on a 24×24 grid and its brand colour. */
  logo?: Logo;
}

export interface Logo {
  path: string;
  hex: string;
}

/** How a logo is filled: its brand colour, or the text colour for a near-black mark (GitHub,
 * Vercel, Notion, Sentry), which would vanish on a dark background. */
export function logoFill(hex: string): string {
  const value = Number.parseInt(hex, 16);
  if (Number.isNaN(value) || hex.length !== 6) return "currentColor";
  const channel = (shift: number) => {
    const c = ((value >> shift) & 255) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  const luminance = 0.2126 * channel(16) + 0.7152 * channel(8) + 0.0722 * channel(0);
  return luminance < 0.05 ? "currentColor" : `#${hex}`;
}

export const CATEGORIES: { id: ConnectorCategory | "all"; label: string }[] = [
  { id: "all", label: "All" },
  { id: "dev", label: "Developer tools" },
  { id: "tracking", label: "Issue tracking" },
  { id: "docs", label: "Docs & knowledge" },
  { id: "design", label: "Design" },
  { id: "chat", label: "Chat" },
  { id: "payments", label: "Payments" },
];

export const ANY_SERVER: Connector = {
  id: "any",
  name: "Any MCP server",
  category: "dev",
  url: "",
  auth: ["api_key", "oauth", "none"],
  summary: "Your own or a partner's server, by its URL",
  color: "#7c3aed",
  logo: siModelcontextprotocol,
};

export const CONNECTORS: Connector[] = [
  {
    id: "github",
    name: "GitHub",
    category: "dev",
    url: "https://api.githubcopilot.com/mcp/",
    auth: ["oauth", "api_key"],
    keyHint: "A fine-grained personal access token",
    summary: "Repositories, issues and pull requests",
    color: "#24292f",
    logo: siGithub,
  },
  {
    id: "sentry",
    name: "Sentry",
    category: "dev",
    url: "https://mcp.sentry.dev/mcp",
    auth: ["oauth"],
    summary: "Errors, issues and releases",
    color: "#362d59",
    logo: siSentry,
  },
  {
    id: "vercel",
    name: "Vercel",
    category: "dev",
    url: "https://mcp.vercel.com",
    auth: ["oauth"],
    summary: "Projects, deployments and logs",
    color: "#000000",
    logo: siVercel,
  },
  {
    id: "supabase",
    name: "Supabase",
    category: "dev",
    url: "https://mcp.supabase.com/mcp",
    auth: ["oauth", "api_key"],
    keyHint: "A personal access token",
    summary: "Projects, tables and SQL",
    color: "#3ecf8e",
    logo: siSupabase,
  },
  {
    id: "huggingface",
    name: "Hugging Face",
    category: "dev",
    url: "https://huggingface.co/mcp",
    auth: ["none", "api_key"],
    keyHint: "A Hugging Face access token (optional)",
    summary: "Models, datasets and Spaces",
    color: "#ff9d00",
    logo: siHuggingface,
  },
  {
    id: "linear",
    name: "Linear",
    category: "tracking",
    url: "https://mcp.linear.app/mcp",
    auth: ["oauth", "api_key"],
    keyHint: "A Linear personal API key",
    summary: "Issues, projects and cycles",
    color: "#5e6ad2",
    logo: siLinear,
  },
  {
    id: "atlassian",
    name: "Jira & Confluence",
    category: "tracking",
    url: "https://mcp.atlassian.com/v1/mcp",
    auth: ["oauth"],
    summary: "Jira issues and Confluence pages",
    color: "#0052cc",
    logo: siAtlassian,
  },
  {
    id: "notion",
    name: "Notion",
    category: "docs",
    url: "https://mcp.notion.com/mcp",
    auth: ["oauth"],
    summary: "Pages and databases",
    color: "#191919",
    logo: siNotion,
  },
  {
    id: "deepwiki",
    name: "DeepWiki",
    category: "docs",
    url: "https://mcp.deepwiki.com/mcp",
    auth: ["none"],
    summary: "Questions about public GitHub repositories",
    color: "#2563eb",
  },
  {
    id: "context7",
    name: "Context7",
    category: "docs",
    url: "https://mcp.context7.com/mcp",
    auth: ["none", "api_key"],
    keyHint: "A Context7 API key (optional)",
    summary: "Current library and framework docs",
    color: "#059669",
  },
  {
    id: "cloudflare-docs",
    name: "Cloudflare Docs",
    category: "docs",
    url: "https://docs.mcp.cloudflare.com/mcp",
    auth: ["none"],
    summary: "Search Cloudflare's documentation",
    color: "#f38020",
    logo: siCloudflare,
  },
  {
    id: "figma",
    name: "Figma",
    category: "design",
    url: "https://mcp.figma.com/mcp",
    auth: ["oauth"],
    summary: "Design files, frames and variables",
    color: "#a259ff",
    logo: siFigma,
  },
  {
    id: "slack",
    name: "Slack",
    category: "chat",
    url: "https://mcp.slack.com/mcp",
    auth: ["oauth"],
    summary: "Channels, messages and search",
    color: "#4a154b",
  },
  {
    id: "stripe",
    name: "Stripe",
    category: "payments",
    url: "https://mcp.stripe.com",
    auth: ["api_key", "oauth"],
    keyHint: "A restricted API key (rk_…), with only the access agents need",
    summary: "Customers, payments and products",
    color: "#635bff",
    logo: siStripe,
  },
];

/** The connectors a search and a category show, "Any MCP server" first when it matches. */
export function findConnectors(query: string, category: ConnectorCategory | "all"): Connector[] {
  const needle = query.trim().toLowerCase();
  const matches = (c: Connector) =>
    (category === "all" || c.category === category) &&
    (!needle || `${c.name} ${c.summary} ${c.url}`.toLowerCase().includes(needle));
  const found = CONNECTORS.filter(matches);
  const any =
    !needle || `${ANY_SERVER.name} ${ANY_SERVER.summary} url`.toLowerCase().includes(needle);
  return category === "all" && any ? [ANY_SERVER, ...found] : found;
}

/** A plugin id from a display name: what agents call its tools (plugin.<id>.<tool>). */
export function pluginIdOf(name: string): string {
  const slug = name
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .replace(/^[0-9_]+/, "")
    .slice(0, 31)
    .replace(/_+$/, "");
  return slug.length >= 2 ? slug : "";
}

/** Two letters for a connector's tile. */
export function initialsOf(name: string): string {
  const words = name.split(/[^A-Za-z0-9]+/).filter(Boolean);
  if (words.length > 1) return `${words[0]?.[0] ?? ""}${words[1]?.[0] ?? ""}`.toUpperCase();
  const word = words[0] ?? "?";
  return word.charAt(0).toUpperCase() + word.slice(1, 2).toLowerCase();
}

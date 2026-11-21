import {
  BookText,
  Building2,
  Cpu,
  KanbanSquare,
  KeyRound,
  KeySquare,
  type LucideIcon,
  Plug,
  Route,
  ShieldCheck,
  UserRound,
  Users,
  Wallet,
} from "lucide-react";
import { Link } from "react-router";

import { ThemeSwitch } from "@/app/shell/TopBar";
import { DangerZone } from "@/features/settings/DangerZone";
import { useSession } from "@/features/session/org-context";

const SECTIONS: { to: string; title: string; detail: string; icon: LucideIcon }[] = [
  {
    to: "/settings/account",
    title: "Your account",
    detail: "Your name, password and the sessions signed in as you.",
    icon: UserRound,
  },
  {
    to: "/settings/members",
    title: "Members and roles",
    detail: "Invite people, change roles and revoke invitations.",
    icon: Users,
  },
  {
    to: "/settings/providers",
    title: "Model providers",
    detail: "Connect providers with write-only API keys and test the connection.",
    icon: KeyRound,
  },
  {
    to: "/settings/models",
    title: "Models",
    detail: "Tiers, prices per million tokens and which models agents may use.",
    icon: Cpu,
  },
  {
    to: "/settings/routing",
    title: "Model routing",
    detail: "Which models agents use for each kind of work, with a simulator.",
    icon: Route,
  },
  {
    to: "/settings/budget",
    title: "Organization budget",
    detail: "The ceiling on AI spend across all projects, and what happens when it is reached.",
    icon: Wallet,
  },
  {
    to: "/settings/playbooks",
    title: "Playbooks",
    detail: "Your own instructions for an agent role, checked for prompt injection first.",
    icon: BookText,
  },
  {
    to: "/settings/plugins",
    title: "Plugins",
    detail: "Your own tools for agents, by manifest: HTTP endpoints or a remote MCP server.",
    icon: Plug,
  },
  {
    to: "/settings/integrations",
    title: "Integrations",
    detail: "Connect Jira, Azure DevOps, Linear, Trello or GitHub Projects for work items.",
    icon: KanbanSquare,
  },
  {
    to: "/settings/tokens",
    title: "Personal API tokens",
    detail: "Create and revoke tokens for scripts and CI.",
    icon: KeySquare,
  },
];

const PLATFORM_SECTIONS: typeof SECTIONS = [
  {
    to: "/admin/routing",
    title: "Platform routing policy",
    detail:
      "The defaults every organization’s routing rules apply on top of. Platform admins only.",
    icon: ShieldCheck,
  },
  {
    to: "/admin/integrity",
    title: "Integrity checks",
    detail:
      "The daily audit chain, anchor and false-pass checks of this platform. Platform admins only.",
    icon: ShieldCheck,
  },
  {
    to: "/admin/organizations",
    title: "Deleted organizations",
    detail: "Restore an organization deleted in the last 30 days. Platform admins only.",
    icon: Building2,
  },
];

export function SettingsPage() {
  const { me, org } = useSession();
  const sections = me.user.is_platform_admin ? [...SECTIONS, ...PLATFORM_SECTIONS] : SECTIONS;
  return (
    <div className="mx-auto max-w-3xl space-y-8">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Settings</h1>
        <p className="text-sm text-muted-foreground">
          Organization access, models and your own preferences.
        </p>
      </div>
      <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {sections.map(({ to, title, detail, icon: Icon }) => (
          <li key={to}>
            <Link
              to={to}
              className="flex h-full gap-3 rounded-lg border border-border bg-card p-4 transition-colors hover:border-accent"
            >
              <Icon aria-hidden="true" className="mt-0.5 size-5 shrink-0 text-accent" />
              <span>
                <span className="block font-medium">{title}</span>
                <span className="block text-sm text-muted-foreground">{detail}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>
      <section className="space-y-2">
        <h2 className="text-lg font-semibold">Appearance</h2>
        <div className="flex items-center gap-3 text-sm">
          <span className="text-muted-foreground">Theme</span>
          <div className="[&>div]:flex">
            <ThemeSwitch />
          </div>
        </div>
      </section>
      {org ? <DangerZone org={org} /> : null}
    </div>
  );
}

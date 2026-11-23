/** Every settings page, grouped the way the settings navigation and overview show them. */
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

export interface SettingsSection {
  to: string;
  title: string;
  detail: string;
  icon: LucideIcon;
}

export interface SettingsGroup {
  name: string;
  sections: SettingsSection[];
}

const GROUPS: SettingsGroup[] = [
  {
    name: "You",
    sections: [
      {
        to: "/settings/account",
        title: "Your account",
        detail: "Your name, password and the sessions signed in as you.",
        icon: UserRound,
      },
      {
        to: "/settings/tokens",
        title: "Personal API tokens",
        detail: "Create and revoke tokens for scripts and CI.",
        icon: KeySquare,
      },
    ],
  },
  {
    name: "Organization",
    sections: [
      {
        to: "/settings/members",
        title: "Members and roles",
        detail: "Invite people, change roles and revoke invitations.",
        icon: Users,
      },
      {
        to: "/settings/integrations",
        title: "Integrations",
        detail: "Connect Jira, Azure DevOps, Linear, Trello or GitHub Projects for work items.",
        icon: KanbanSquare,
      },
      {
        to: "/settings/budget",
        title: "Organization budget",
        detail: "The ceiling on AI spend across all projects, and what happens when it is reached.",
        icon: Wallet,
      },
    ],
  },
  {
    name: "Models",
    sections: [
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
    ],
  },
  {
    name: "Agents",
    sections: [
      {
        to: "/settings/plugins",
        title: "Plugins and integrations",
        detail: "The services and tools your agents can reach: HTTP endpoints and MCP servers.",
        icon: Plug,
      },
      {
        to: "/settings/playbooks",
        title: "Playbooks",
        detail: "Your own instructions for an agent role, checked for prompt injection first.",
        icon: BookText,
      },
    ],
  },
];

const PLATFORM: SettingsGroup = {
  name: "Platform",
  sections: [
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
  ],
};

export function settingsGroups(platformAdmin: boolean): SettingsGroup[] {
  return platformAdmin ? [...GROUPS, PLATFORM] : GROUPS;
}

/** Groups narrowed to the sections whose title or description contains every typed word. */
export function filterGroups(groups: SettingsGroup[], query: string): SettingsGroup[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return groups;
  return groups
    .map((group) => ({
      ...group,
      sections: group.sections.filter((section) => {
        const text = `${section.title} ${section.detail}`.toLowerCase();
        return words.every((word) => text.includes(word));
      }),
    }))
    .filter((group) => group.sections.length > 0);
}

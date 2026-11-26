/**
 * The agent roster: one robot per backend `agent_role` (04 §4.1, `orchestrator/plan.py`).
 *
 * This is presentation metadata only (name, department, look). Whether a robot works, waits or
 * fails always comes from the role's tasks and agent executions, never from this file.
 */

export type RoleKind = "planner" | "analyst" | "writer" | "judge";

export type DepartmentId =
  | "command"
  | "planning"
  | "architecture"
  | "design"
  | "frontend"
  | "backend"
  | "data"
  | "testing"
  | "debugging"
  | "review"
  | "devops"
  | "docs";

export type HeadShape = "box" | "dome" | "capsule";
export type Accessory =
  "antenna" | "headset" | "goggles" | "visor" | "monocle" | "halo" | "crest" | "hardhat" | "ears";

export interface RoleInfo {
  role: string;
  name: string;
  department: DepartmentId;
  kind: RoleKind;
  /** What the role produces, in the user's words (04 §4.1 primary outputs). */
  description: string;
  defaultTier: string;
  accent: string;
  head: HeadShape;
  accessory: Accessory;
}

export const ROLES: readonly RoleInfo[] = [
  {
    role: "orchestrator",
    name: "Orchestrator",
    department: "command",
    kind: "planner",
    description: "Builds the task graph, re-plans when work changes and triages blocked runs.",
    defaultTier: "t3_reasoning",
    accent: "#2563EB",
    head: "dome",
    accessory: "halo",
  },
  {
    role: "requirements_analyst",
    name: "Requirements Analyst",
    department: "planning",
    kind: "analyst",
    description:
      "Turns prompts and documents into a unified spec, user stories and acceptance criteria.",
    defaultTier: "t2_balanced",
    accent: "#0EA5E9",
    head: "box",
    accessory: "monocle",
  },
  {
    role: "research",
    name: "Researcher",
    department: "planning",
    kind: "analyst",
    description: "Recommends the stack and checks compatibility, citing its sources.",
    defaultTier: "t2_balanced",
    accent: "#14B8A6",
    head: "capsule",
    accessory: "antenna",
  },
  {
    role: "architect",
    name: "Architect",
    department: "architecture",
    kind: "analyst",
    description: "Writes the architecture, module map, API contracts and ADRs.",
    defaultTier: "t3_reasoning",
    accent: "#6366F1",
    head: "box",
    accessory: "crest",
  },
  {
    role: "uiux",
    name: "UI/UX Designer",
    department: "design",
    kind: "writer",
    description: "Creates design tokens, the layout system, shared components and page skeletons.",
    defaultTier: "t2_balanced",
    accent: "#EC4899",
    head: "dome",
    accessory: "ears",
  },
  {
    role: "frontend_dev",
    name: "Frontend Developer",
    department: "frontend",
    kind: "writer",
    description: "Builds pages, state, forms and the API client, with the frontend tests it owns.",
    defaultTier: "t2_balanced",
    accent: "#8B5CF6",
    head: "capsule",
    accessory: "headset",
  },
  {
    role: "backend_dev",
    name: "Backend Developer",
    department: "backend",
    kind: "writer",
    description:
      "Builds endpoints, services, validation, auth and jobs, with the backend tests it owns.",
    defaultTier: "t2_balanced",
    accent: "#0D9488",
    head: "box",
    accessory: "headset",
  },
  {
    role: "integrator",
    name: "Integrator",
    department: "backend",
    kind: "writer",
    description: "Wires modules together, edits shared files and resolves merge conflicts.",
    defaultTier: "t2_balanced",
    accent: "#F97316",
    head: "capsule",
    accessory: "antenna",
  },
  {
    role: "database",
    name: "Database Engineer",
    department: "data",
    kind: "writer",
    description: "Designs the schema and writes ORM models, migrations, seeds and indexes.",
    defaultTier: "t2_balanced",
    accent: "#0891B2",
    head: "dome",
    accessory: "visor",
  },
  {
    role: "migration",
    name: "Migration Engineer",
    department: "data",
    kind: "writer",
    description: "Extracts the app model from the source stack and converts it module by module.",
    defaultTier: "t3_reasoning",
    accent: "#A855F7",
    head: "box",
    accessory: "visor",
  },
  {
    role: "testing",
    name: "Test Engineer",
    department: "testing",
    kind: "writer",
    description: "Writes test plans and unit, API, integration and end-to-end tests, then reports.",
    defaultTier: "t2_balanced",
    accent: "#16A34A",
    head: "capsule",
    accessory: "goggles",
  },
  {
    role: "debugging",
    name: "Debugger",
    department: "debugging",
    kind: "writer",
    description:
      "Finds the root cause of a failure and applies the smallest fix with regression evidence.",
    defaultTier: "t2_balanced",
    accent: "#DC2626",
    head: "box",
    accessory: "goggles",
  },
  {
    role: "code_review",
    name: "Code Reviewer",
    department: "review",
    kind: "judge",
    description: "Reviews changes and records findings for the code review gate.",
    defaultTier: "t2_balanced",
    accent: "#CA8A04",
    head: "dome",
    accessory: "monocle",
  },
  {
    role: "security",
    name: "Security Reviewer",
    department: "review",
    kind: "judge",
    description:
      "Audits the code with scanner evidence and records findings for the security gate.",
    defaultTier: "t3_reasoning",
    accent: "#0F172A",
    head: "capsule",
    accessory: "crest",
  },
  {
    role: "devops",
    name: "DevOps Engineer",
    department: "devops",
    kind: "writer",
    description:
      "Writes Dockerfiles, compose files, CI workflows, env templates and deploy scripts.",
    defaultTier: "t2_balanced",
    accent: "#475569",
    head: "box",
    accessory: "hardhat",
  },
  {
    role: "documentation",
    name: "Technical Writer",
    department: "docs",
    kind: "writer",
    description:
      "Writes the README and the install, environment, API, architecture and database docs.",
    defaultTier: "t2_balanced",
    accent: "#B45309",
    head: "dome",
    accessory: "antenna",
  },
  // The transformation's roles (docs 18 §5): they study an application, they write no code.
  {
    role: "strategist",
    name: "Product Strategist",
    department: "planning",
    kind: "analyst",
    description:
      "Compares the ways to transform an application, recommends one and lays out the roadmap.",
    defaultTier: "t3_reasoning",
    accent: "#7C3AED",
    head: "dome",
    accessory: "visor",
  },
  {
    role: "innovation",
    name: "Business Innovation",
    department: "planning",
    kind: "analyst",
    description:
      "Finds processes to simplify or automate, and capabilities that could become a service.",
    defaultTier: "t2_balanced",
    accent: "#DB2777",
    head: "capsule",
    accessory: "antenna",
  },
  {
    role: "cost_analyst",
    name: "Cost Analyst",
    department: "review",
    kind: "judge",
    description: "Explains what each strategy costs to build and run, from the platform's figures.",
    defaultTier: "t1_light",
    accent: "#0F766E",
    head: "box",
    accessory: "goggles",
  },
];

const BY_ROLE = new Map(ROLES.map((r) => [r.role, r]));

/**
 * What each role is called while it studies an application (a `transform` run, docs 18 §5): the
 * same agents, named for the part they play in the study.
 */
export const STUDY_NAMES: Readonly<Record<string, string>> = {
  migration: "Reverse Engineering",
  requirements_analyst: "Business Analyst",
  research: "Research & Development",
  architect: "Solution Architect",
  uiux: "UI/UX Designer",
  security: "Security & Compliance",
  strategist: "Product Strategy",
  innovation: "Business Innovation",
  cost_analyst: "Cost Optimization",
  orchestrator: "Migration Planning",
};

/** The role's name for the kind of run it works in. */
export function roleName(role: string, runKind: string | null | undefined): string {
  return (runKind === "transform" ? STUDY_NAMES[role] : undefined) ?? roleInfo(role).name;
}

/** Unknown roles (new backend roles) still get a robot, in the command department. */
export function roleInfo(role: string): RoleInfo {
  return (
    BY_ROLE.get(role) ?? {
      role,
      name: humanize(role),
      department: "command",
      kind: "writer",
      description: "Agent role reported by the backend.",
      defaultTier: "t2_balanced",
      accent: "#64748B",
      head: "box",
      accessory: "antenna",
    }
  );
}

export function humanize(value: string): string {
  const text = value.replace(/[_.-]+/g, " ").trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : value;
}

export interface DepartmentInfo {
  id: DepartmentId;
  name: string;
}

export const DEPARTMENTS: readonly DepartmentInfo[] = [
  { id: "command", name: "Command center" },
  { id: "planning", name: "Planning" },
  { id: "architecture", name: "Architecture" },
  { id: "design", name: "Design studio" },
  { id: "frontend", name: "Frontend" },
  { id: "backend", name: "Backend" },
  { id: "data", name: "Data" },
  { id: "testing", name: "Testing lab" },
  { id: "debugging", name: "Debug bay" },
  { id: "review", name: "Review" },
  { id: "devops", name: "DevOps" },
  { id: "docs", name: "Docs library" },
];

export function departmentName(id: DepartmentId): string {
  return DEPARTMENTS.find((d) => d.id === id)?.name ?? id;
}

export function tierLabel(tier: string | null | undefined): string {
  switch (tier) {
    case "t1_light":
      return "Light";
    case "t2_balanced":
      return "Balanced";
    case "t3_reasoning":
      return "Reasoning";
    case null:
    case undefined:
      return "—";
    default:
      return humanize(tier);
  }
}

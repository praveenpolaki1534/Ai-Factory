/** Technology choices for project creation and their API shapes (13 §2.0 Project.tech_stack, §2.17). */

export interface Choice {
  value: string;
  label: string;
  language: string | null;
}

export const FRONTENDS: readonly Choice[] = [
  { value: "react", label: "React", language: "typescript" },
  { value: "nextjs", label: "Next.js", language: "typescript" },
  { value: "vue", label: "Vue", language: "typescript" },
  { value: "angular", label: "Angular", language: "typescript" },
  { value: "svelte", label: "Svelte", language: "typescript" },
  { value: "blade", label: "Laravel Blade", language: "php" },
  { value: "none", label: "No frontend", language: null },
];

export const BACKENDS: readonly Choice[] = [
  { value: "fastapi", label: "FastAPI", language: "python" },
  { value: "django", label: "Django", language: "python" },
  { value: "express", label: "Express", language: "typescript" },
  { value: "nestjs", label: "NestJS", language: "typescript" },
  { value: "laravel", label: "Laravel", language: "php" },
  { value: "spring", label: "Spring Boot", language: "java" },
  { value: "aspnet", label: ".NET (ASP.NET Core)", language: "csharp" },
  { value: "none", label: "No backend", language: null },
];

export const DATABASES: readonly Choice[] = [
  { value: "postgresql", label: "PostgreSQL", language: null },
  { value: "mysql", label: "MySQL", language: null },
  { value: "sqlite", label: "SQLite", language: null },
  { value: "mongodb", label: "MongoDB", language: null },
  { value: "sqlserver", label: "SQL Server", language: null },
  { value: "none", label: "No database", language: null },
];

export const FRONTEND_LANGUAGES = [
  { value: "typescript", label: "TypeScript" },
  { value: "javascript", label: "JavaScript" },
] as const;

/** Allowlist of modernization operations (13 §2.17, enum modernize_operation). */
export const MODERNIZE_OPERATIONS = [
  { value: "code_refactoring", label: "Code modernization and refactoring" },
  { value: "framework_upgrade", label: "Framework upgrade" },
  { value: "dependency_upgrade", label: "Dependency upgrade" },
  { value: "performance_optimization", label: "Performance optimization" },
  { value: "ui_modernization", label: "UI modernization" },
  { value: "backend_modernization", label: "Backend modernization" },
  { value: "database_optimization", label: "Database optimization" },
  { value: "security_improvements", label: "Security improvements" },
  { value: "architecture_improvements", label: "Architecture improvements" },
  { value: "add_features", label: "Feature enhancement" },
  { value: "implement_missing", label: "Implement missing functionality" },
  { value: "improve_testing", label: "Improve testing" },
  { value: "generate_docs", label: "Generate documentation" },
] as const;

export type ModernizeOperation = (typeof MODERNIZE_OPERATIONS)[number]["value"];

export interface StackChoice {
  frontend: string;
  frontendLanguage: string;
  backend: string;
  database: string;
}

export interface MigrationPreset {
  id: string;
  label: string;
  source: StackChoice;
  target: StackChoice;
}

export const MIGRATION_PRESETS: readonly MigrationPreset[] = [
  {
    id: "php-python",
    label: "PHP to Python",
    source: {
      frontend: "blade",
      frontendLanguage: "javascript",
      backend: "laravel",
      database: "mysql",
    },
    target: {
      frontend: "react",
      frontendLanguage: "typescript",
      backend: "fastapi",
      database: "postgresql",
    },
  },
  {
    id: "dotnet-fastapi",
    label: ".NET to FastAPI",
    source: {
      frontend: "none",
      frontendLanguage: "typescript",
      backend: "aspnet",
      database: "sqlserver",
    },
    target: {
      frontend: "none",
      frontendLanguage: "typescript",
      backend: "fastapi",
      database: "postgresql",
    },
  },
  {
    id: "java-node",
    label: "Java to Node.js",
    source: {
      frontend: "none",
      frontendLanguage: "typescript",
      backend: "spring",
      database: "postgresql",
    },
    target: {
      frontend: "none",
      frontendLanguage: "typescript",
      backend: "nestjs",
      database: "postgresql",
    },
  },
  {
    id: "laravel-django",
    label: "Laravel to Django",
    source: {
      frontend: "blade",
      frontendLanguage: "javascript",
      backend: "laravel",
      database: "mysql",
    },
    target: {
      frontend: "react",
      frontendLanguage: "typescript",
      backend: "django",
      database: "postgresql",
    },
  },
  {
    id: "react-js-ts",
    label: "React JavaScript to TypeScript",
    source: {
      frontend: "react",
      frontendLanguage: "javascript",
      backend: "none",
      database: "none",
    },
    target: {
      frontend: "react",
      frontendLanguage: "typescript",
      backend: "none",
      database: "none",
    },
  },
];

function find(list: readonly Choice[], value: string): Choice | undefined {
  return list.find((c) => c.value === value);
}

/** `{frontend:{framework,language}, backend:{framework,language}, database:{engine}}`, parts omitted when "none". */
export function stackToApi(choice: StackChoice, recommended = false): Record<string, unknown> {
  const stack: Record<string, unknown> = {};
  if (choice.frontend !== "none") {
    stack.frontend = {
      framework: choice.frontend,
      language: choice.frontend === "blade" ? "php" : choice.frontendLanguage,
    };
  }
  const backend = find(BACKENDS, choice.backend);
  if (backend && backend.value !== "none")
    stack.backend = { framework: backend.value, language: backend.language };
  if (choice.database !== "none") stack.database = { engine: choice.database };
  if (recommended) stack.recommended = true;
  return stack;
}

export function describeStack(choice: StackChoice): string {
  const parts = [
    choice.frontend !== "none" ? find(FRONTENDS, choice.frontend)?.label : null,
    choice.backend !== "none" ? find(BACKENDS, choice.backend)?.label : null,
    choice.database !== "none" ? find(DATABASES, choice.database)?.label : null,
  ].filter((p): p is string => Boolean(p));
  return parts.length > 0 ? parts.join(", ") : "Nothing selected";
}

/** Design reference links are kept in the stored prompt so requirements can cite them. */
export function promptWithReferences(prompt: string, links: string): string {
  const urls = links
    .split(/\s+/)
    .map((u) => u.trim())
    .filter((u) => /^https?:\/\//i.test(u));
  if (urls.length === 0) return prompt;
  return `${prompt.trimEnd()}\n\n## Design references\n\n${urls.map((u) => `- ${u}`).join("\n")}\n`;
}

/** Only https Git URLs without embedded credentials are accepted (13 §2.8, 09 SC-30). */
export function gitUrlProblem(url: string): string | null {
  const value = url.trim();
  if (!value) return "Enter the repository URL";
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return "Enter a full https URL, for example https://github.com/acme/shop.git";
  }
  if (parsed.protocol !== "https:") return "Only https repository URLs are accepted";
  if (parsed.username || parsed.password)
    return "Remove the credentials from the URL; use the access token field instead";
  return null;
}

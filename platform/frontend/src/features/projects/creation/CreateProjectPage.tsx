import {
  ArrowRightLeft,
  CheckCircle2,
  CircleDashed,
  FileText,
  Loader2,
  PackagePlus,
  Puzzle,
  Trash2,
  Unplug,
  Wrench,
  XCircle,
} from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link, useNavigate } from "react-router";

import { useEndpoints } from "@/api/capabilities";
import { ApiProblem } from "@/api/http";
import { projectUrl } from "@/app/shell/current-project";
import { EmptyState, ProblemAlert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import { Field, Input, Select, Textarea } from "@/components/ui/field";
import { BranchField } from "@/features/projects/creation/BranchField";
import { DropZone } from "@/features/projects/DocumentUploader";
import {
  importGitRepository,
  proposeScope,
  startExecute,
  startFeature,
  startModernize,
  startSourceAnalysis,
  uploadRepositoryZip,
  waitForImport,
} from "@/features/projects/creation/requests";
import {
  BACKENDS,
  DATABASES,
  describeStack,
  FRONTEND_LANGUAGES,
  FRONTENDS,
  gitUrlProblem,
  MIGRATION_PRESETS,
  MODERNIZE_OPERATIONS,
  type ModernizeOperation,
  promptWithReferences,
  type StackChoice,
  stackToApi,
} from "@/features/projects/creation/stacks";
import {
  formatBytes,
  type Project,
  uploadDocuments,
  useCreateProject,
} from "@/features/projects/queries";
import { useSession } from "@/features/session/org-context";
import { canCreateProjects } from "@/features/session/queries";
import { cn } from "@/lib/utils";

type Mode = "build" | "modernize" | "migrate" | "extend";
/**
 * How a new application starts: its product scope and phases first (reviewed and approved on the
 * Scope page, where approval starts phase 1), the factory straight from the description, or
 * nothing yet.
 */
type StartWith = "scope" | "build" | "later";

const START_CHOICES: { id: StartWith; label: string; hint: string }[] = [
  {
    id: "scope",
    label: "Review the scope and phases first",
    hint: "The platform proposes the features and splits them into phases. You approve, then phase 1 is built.",
  },
  {
    id: "build",
    label: "Start building right away",
    hint: "The factory plans the whole description at once, without a scope review.",
  },
  { id: "later", label: "Create only", hint: "Start it later from the Scope page or the office." },
];

const MODES: { id: Mode; title: string; text: string; inputs: string; icon: typeof PackagePlus }[] =
  [
    {
      id: "build",
      title: "Build new application",
      text: "Describe the app, attach your PRD and references, pick a stack.",
      inputs: "Prompt, PRD, reference documents, technology, database",
      icon: PackagePlus,
    },
    {
      id: "modernize",
      title: "Modernize existing project",
      text: "Import a repository and choose what to improve.",
      inputs: "Git repository or ZIP, modernization goals",
      icon: Wrench,
    },
    {
      id: "migrate",
      title: "Migrate technology stack",
      text: "Move a codebase to another framework or database, checked against the original.",
      inputs: "Source and target stack, databases, requirements",
      icon: ArrowRightLeft,
    },
    {
      id: "extend",
      title: "Extend existing application",
      text: "Import your application and describe a new feature. It is built in your code, components and look, without disturbing what works.",
      inputs: "Git repository or ZIP, the feature to add",
      icon: Puzzle,
    },
  ];

const PROMPT_MAX = 50_000;
const FEATURE_MAX = 20_000;
const MAX_CONSTRAINTS = 20;
const MAX_FILES = 20;

type StepStatus = "running" | "done" | "failed" | "waiting" | "skipped";

interface Step {
  id: string;
  label: string;
  status: StepStatus;
  detail: string | null;
}

const DEFAULT_STACK: StackChoice = {
  frontend: "react",
  frontendLanguage: "typescript",
  backend: "fastapi",
  database: "postgresql",
};

function problemText(error: unknown): string {
  if (error instanceof ApiProblem) {
    // A field error says what is wrong; the title alone is only "Request validation failed".
    const field = Object.values(error.fieldErrors())[0];
    return field ?? error.problem?.detail ?? error.problem?.title ?? error.message;
  }
  return error instanceof Error ? error.message : "The request did not complete.";
}

/** `/projects/new`: the project creation workspace (02 §8.2, FR-UI-02). */
export function CreateProjectPage() {
  const { org } = useSession();
  const navigate = useNavigate();
  const create = useCreateProject();
  const served = useEndpoints({
    execute: "POST /api/v1/projects/{project_id}/execute",
    repository: "POST /api/v1/projects/{project_id}/repository",
    upload: "POST /api/v1/projects/{project_id}/repository/upload",
    modernize: "POST /api/v1/projects/{project_id}/modernize",
    feature: "POST /api/v1/projects/{project_id}/features",
    migrate: "POST /api/v1/projects/{project_id}/migrate",
    analyze: "POST /api/v1/projects/{project_id}/analyze",
    scope: "POST /api/v1/projects/{project_id}/scope/propose",
  });

  const [mode, setMode] = useState<Mode>("build");
  const [name, setName] = useState("");
  const [visibility, setVisibility] = useState<"private" | "organization">("private");
  const [aiMode, setAiMode] = useState<"economy" | "balanced" | "quality">("balanced");
  const [autonomy, setAutonomy] = useState<"supervised" | "autonomous">("supervised");
  const [budget, setBudget] = useState("");
  // Build
  const [prompt, setPrompt] = useState("");
  const [links, setLinks] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [stack, setStack] = useState<StackChoice>(DEFAULT_STACK);
  const [recommend, setRecommend] = useState(false);
  const [startWith, setStartWith] = useState<StartWith>("scope");
  // Modernize / migrate source
  const [repoKind, setRepoKind] = useState<"git" | "zip">("git");
  const [gitUrl, setGitUrl] = useState("");
  const [gitRef, setGitRef] = useState("main");
  const [token, setToken] = useState("");
  const [zip, setZip] = useState<File | null>(null);
  const [operations, setOperations] = useState<Set<ModernizeOperation>>(
    new Set(["code_refactoring", "improve_testing"]),
  );
  const [notes, setNotes] = useState("");
  // Extend
  const [feature, setFeature] = useState("");
  const [keep, setKeep] = useState("");
  // Migrate
  const [source, setSource] = useState<StackChoice>(MIGRATION_PRESETS[0]?.source ?? DEFAULT_STACK);
  const [target, setTarget] = useState<StackChoice>(MIGRATION_PRESETS[0]?.target ?? DEFAULT_STACK);

  const [steps, setSteps] = useState<Step[] | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [touched, setTouched] = useState(false);

  // A scope review needs its endpoint; without it the factory starts from the description (and
  // where that is not served either, the progress says so).
  const start: StartWith =
    startWith === "scope" && served.scope === "missing" ? "build" : startWith;
  const startsNothing = start === "later" || (start === "build" && served.execute === "missing");

  if (!org) return <EmptyState title="No organization selected" />;
  if (!canCreateProjects(org.role)) {
    return (
      <EmptyState title="You cannot create projects in this organization">
        Org viewers have read-only access. Ask an owner or admin for the member role.
      </EmptyState>
    );
  }

  const fields = create.error instanceof ApiProblem ? create.error.fieldErrors() : {};
  const sourceProblem =
    mode === "build"
      ? null
      : repoKind === "git"
        ? gitUrlProblem(gitUrl)
        : zip
          ? null
          : "Choose a ZIP file";
  const problems: string[] = [];
  if (!name.trim()) problems.push("Name the project");
  if (mode === "build" && !prompt.trim() && files.length === 0)
    problems.push("Describe what to build or attach a PRD");
  if (prompt.length > PROMPT_MAX)
    problems.push(`Keep the prompt under ${String(PROMPT_MAX)} characters`);
  if (files.length > MAX_FILES) problems.push(`Attach at most ${String(MAX_FILES)} documents`);
  if (sourceProblem) problems.push(sourceProblem);
  if (mode === "modernize" && operations.size === 0)
    problems.push("Pick at least one modernization goal");
  // What must still hold after the change: one line each (13 §2.17 `constraints`).
  const constraints = keep
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  if (mode === "extend") {
    if (!feature.trim()) problems.push("Describe the feature to add");
    if (feature.length > FEATURE_MAX)
      problems.push(`Keep the feature under ${String(FEATURE_MAX)} characters`);
    if (constraints.length > MAX_CONSTRAINTS)
      problems.push(`List at most ${String(MAX_CONSTRAINTS)} things that must not change`);
    if (constraints.some((c) => c.length > 500))
      problems.push("Keep each thing that must not change under 500 characters");
  }
  if (budget && !(Number(budget) > 0))
    problems.push("Enter a budget above zero, or leave it empty");
  const running = steps?.some((s) => s.status === "running") ?? false;

  const update = (id: string, patch: Partial<Step>) => {
    setSteps((current) => current?.map((s) => (s.id === id ? { ...s, ...patch } : s)) ?? null);
  };

  const submit = async () => {
    setTouched(true);
    if (problems.length > 0) return;
    const plan: Step[] = [
      { id: "create", label: "Create the project", status: "running", detail: null },
    ];
    if (files.length > 0)
      plan.push({
        id: "documents",
        label: `Upload ${String(files.length)} document${files.length === 1 ? "" : "s"}`,
        status: "skipped",
        detail: null,
      });
    if (mode !== "build")
      plan.push({
        id: "import",
        label: repoKind === "git" ? "Import the Git repository" : "Upload the source ZIP",
        status: "skipped",
        detail: null,
      });
    // A modernize run measures the source itself; where it is not served, the analysis is what
    // can be done. A migration starts from the analysis: the person chooses how the migrated UI
    // looks on the application's own screens (Source Analysis) and starts it there.
    if ((mode === "modernize" && served.modernize === "missing") || mode === "migrate")
      plan.push({
        id: "analyze",
        label: "Analyse the source code",
        status: "skipped",
        detail: null,
      });
    plan.push({
      id: "start",
      label:
        mode === "build"
          ? start === "scope"
            ? "Propose the product scope and phases"
            : "Start the factory"
          : mode === "modernize"
            ? "Start the modernization run"
            : mode === "extend"
              ? "Measure the application and plan the feature"
              : "Choose the migrated UI and start the migration",
      status: "skipped",
      detail: mode === "build" && start === "later" ? "You chose to start it later" : null,
    });
    setSteps(plan);

    const text = mode === "build" ? promptWithReferences(prompt, links) : notes.trim();
    const description = text.trim() === "" ? null : text;
    let created: Project;
    try {
      created = await create.mutateAsync({
        organization_id: org.id,
        name: name.trim(),
        mode,
        description,
        visibility,
        ai_mode: aiMode,
        autonomy,
        // No per-task token limit: a large task takes what it needs; the AI budget (USD) pauses
        // the run for approval, and the loop guards stop an agent that is getting nowhere.
        settings: { require_plan_approval: autonomy === "supervised" },
        ...(budget ? { budget_usd: budget } : {}),
        ...(mode === "build" ? { tech_stack: stackToApi(stack, recommend) } : {}),
        ...(mode === "migrate"
          ? {
              source_stack: stackToApi(source),
              target_stack: stackToApi(target),
              tech_stack: stackToApi(target),
            }
          : {}),
      });
    } catch (error) {
      if (error instanceof ApiProblem && Object.keys(error.fieldErrors()).length > 0) {
        setSteps(null);
        return;
      }
      update("create", { status: "failed", detail: problemText(error) });
      return;
    }
    setProject(created);
    update("create", { status: "done", detail: created.name });

    let ok = true;
    const documentIds: string[] = [];
    if (files.length > 0) {
      update("documents", { status: "running" });
      try {
        const items = await uploadDocuments(created.id, files);
        for (const item of items) if ("doc_kind" in item) documentIds.push(item.id);
        const rejected = items.length - documentIds.length;
        update("documents", {
          status: rejected > 0 ? "failed" : "done",
          detail:
            rejected > 0
              ? `${String(rejected)} rejected; see the project page for the reasons`
              : `${String(items.length)} accepted`,
        });
        if (rejected > 0) ok = false;
      } catch (error) {
        update("documents", { status: "failed", detail: problemText(error) });
        ok = false;
      }
    }

    // Modernize and migrate start from what the application does: its source, analysed.
    let analysisStarted = false;
    let scopeStarted = false;
    if (mode !== "build") {
      const op = repoKind === "git" ? served.repository : served.upload;
      if (op === "missing") {
        update("import", {
          status: "waiting",
          detail: `Repository import arrives in P5 (${repoKind === "git" ? "POST …/repository" : "POST …/repository/upload"})`,
        });
        ok = false;
      } else {
        update("import", { status: "running" });
        try {
          const imported =
            repoKind === "git" || !zip
              ? await importGitRepository(created.id, gitUrl, gitRef, token)
              : await uploadRepositoryZip(created.id, zip);
          update("import", { status: "running", detail: "Unpacking the archive…" });
          const finished = await waitForImport(created.id, imported);
          if (finished.status === "imported") {
            update("import", {
              status: "done",
              detail:
                finished.file_count != null
                  ? `${String(finished.file_count)} files imported`
                  : "Imported",
            });
            if ((mode === "modernize" && served.modernize !== "missing") || mode === "extend") {
              // The run measures the source as its first step. (A project has one active run at a
              // time, so an extend project's analysis is the feature run's, not a run of its own.)
            } else if (served.analyze === "missing") {
              update("analyze", {
                status: "waiting",
                detail: "Source analysis arrives in P5 (POST …/analyze)",
              });
            } else {
              update("analyze", { status: "running" });
              try {
                const run = await startSourceAnalysis(created.id);
                analysisStarted = true;
                update("analyze", {
                  status: "done",
                  detail: `Run #${String(run.run_no)} reads the endpoints, data and use cases`,
                });
              } catch (error) {
                update("analyze", { status: "failed", detail: problemText(error) });
              }
            }
          } else if (finished.status === "importing") {
            update("import", {
              status: "done",
              detail:
                mode === "extend"
                  ? "Still importing: add the feature from the office when it is done"
                  : "Still importing: analyse it from Source Analysis when it is done",
            });
            // A feature needs the imported code to add to.
            if (mode === "extend") ok = false;
          } else {
            update("import", {
              status: "failed",
              detail: finished.error ?? `Import ${finished.status}`,
            });
            ok = false;
          }
        } catch (error) {
          update("import", { status: "failed", detail: problemText(error) });
          ok = false;
        }
      }
      setToken("");
    }

    const startServed =
      mode === "build"
        ? served.execute
        : mode === "modernize"
          ? served.modernize
          : mode === "extend"
            ? served.feature
            : served.migrate;
    if (mode === "build" && start === "later") {
      // Explicitly deferred; the office has a Start Factory button.
    } else if (mode === "build" && start === "scope") {
      // Development starts from an approved scope: the analyst proposes the features and phases,
      // the person reviews and approves them on the Scope page, and approval builds phase 1.
      update("start", { status: "running" });
      try {
        await proposeScope(created.id);
        scopeStarted = true;
        update("start", {
          status: "done",
          detail: "Review the features and phases on the Scope page, then approve to build phase 1",
        });
      } catch (error) {
        update("start", { status: "failed", detail: problemText(error) });
        ok = false;
      }
    } else if (mode === "migrate") {
      update("start", {
        status: "skipped",
        detail:
          startServed === "missing"
            ? "Migration runs arrive in P6 (POST …/migrate)."
            : "On Source Analysis, once the analysis is in: keep the same UI or pick a modern layout, then start",
      });
    } else if (startServed === "missing") {
      update("start", {
        status: "waiting",
        detail:
          mode === "build"
            ? "Starting runs arrives with the planner (POST …/execute). Start it from the office later."
            : mode === "extend"
              ? "Feature runs are not served by this API (POST …/features)."
              : "Modernization runs arrive in P6 (POST …/modernize).",
      });
      ok = false;
    } else if (ok || mode === "build") {
      update("start", { status: "running" });
      try {
        const run =
          mode === "build"
            ? await startExecute(created.id, description ?? "", documentIds)
            : mode === "extend"
              ? await startFeature(created.id, feature, documentIds, constraints)
              : await startModernize(
                  created.id,
                  // In the order the list shows them.
                  MODERNIZE_OPERATIONS.map((op) => op.value).filter((op) => operations.has(op)),
                  [],
                  notes,
                );
        const approval = autonomy === "supervised" ? "; the plan waits for your approval" : "";
        update("start", {
          status: "done",
          detail:
            mode === "modernize"
              ? `Run #${String(run.run_no)} builds, starts and tests the untouched code, then plans the changes${approval}`
              : mode === "extend"
                ? `Run #${String(run.run_no)} builds, starts and tests your application as it is, studies the code the feature touches, then plans it${approval}`
                : `Run #${String(run.run_no)} queued`,
        });
      } catch (error) {
        update("start", { status: "failed", detail: problemText(error) });
        ok = false;
      }
    } else {
      update("start", {
        status: "skipped",
        detail: "Skipped because an earlier step did not finish",
      });
    }

    // A migration and a source analysis are followed on the Source Analysis page; a modernize
    // run, like a build, in the office.
    if (analysisStarted) void navigate(projectUrl(created.id, "analysis"));
    else if (scopeStarted) void navigate(projectUrl(created.id, "scope"));
    else if (ok) void navigate(projectUrl(created.id, "office"));
  };

  if (steps) {
    return (
      <Progress
        steps={steps}
        project={project}
        running={running}
        onBack={() => {
          setSteps(null);
        }}
      />
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight">Build new application</h1>
        <p className="text-sm text-muted-foreground">
          Choose what you are starting from. The agents read everything you provide, and every
          requirement traces back to it.
        </p>
      </div>

      <fieldset>
        <legend className="sr-only">What are you starting from?</legend>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {MODES.map(({ id, title, text, inputs, icon: Icon }) => (
            <label
              key={id}
              className={cn(
                "relative flex cursor-pointer flex-col gap-2 rounded-xl border bg-card p-5 transition-colors has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring",
                mode === id
                  ? "border-accent ring-1 ring-accent"
                  : "border-border hover:border-accent/50",
              )}
            >
              <input
                type="radio"
                name="mode"
                value={id}
                checked={mode === id}
                onChange={() => {
                  setMode(id);
                }}
                className="sr-only"
              />
              <span
                className={cn(
                  "flex size-10 items-center justify-center rounded-lg",
                  mode === id ? "bg-accent text-accent-foreground" : "bg-accent-soft text-accent",
                )}
              >
                <Icon aria-hidden="true" className="size-5" />
              </span>
              <span className="text-base font-semibold">{title}</span>
              <span className="text-sm text-muted-foreground">{text}</span>
              <span className="mt-auto pt-2 text-xs text-muted-foreground">
                You provide: {inputs}
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      <form
        noValidate
        className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]"
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div className="space-y-6">
          {create.error && Object.keys(fields).length === 0 ? (
            <ProblemAlert error={create.error} />
          ) : null}

          {mode === "build" ? (
            <>
              <Section title="What should the factory build?">
                <Field
                  label="Describe the application"
                  error={fields.description}
                  hint={`Markdown. ${String(prompt.length)} / ${String(PROMPT_MAX)} characters. Saved as a project document.`}
                >
                  {(props) => (
                    <Textarea
                      {...props}
                      rows={8}
                      value={prompt}
                      placeholder="An e-commerce app with products, cart, orders, Stripe payments and an admin dashboard."
                      onChange={(e) => {
                        setPrompt(e.target.value);
                      }}
                    />
                  )}
                </Field>
                <Documents files={files} setFiles={setFiles} />
                <Field
                  label="Design references (optional)"
                  hint="Links to designs or sites you like, one per line. Attach screenshots above."
                >
                  {(props) => (
                    <Textarea
                      {...props}
                      rows={3}
                      className="min-h-20"
                      value={links}
                      placeholder="https://www.figma.com/file/…"
                      onChange={(e) => {
                        setLinks(e.target.value);
                      }}
                    />
                  )}
                </Field>
              </Section>
              <Section title="Technology">
                <label className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={recommend}
                    onChange={(e) => {
                      setRecommend(e.target.checked);
                    }}
                    className="size-4 accent-[#2563EB]"
                  />
                  Let the Researcher recommend a stack (your choice below is the starting point)
                </label>
                <StackPicker value={stack} onChange={setStack} />
              </Section>
            </>
          ) : (
            <>
              <SourceSection
                orgId={org.id}
                kind={repoKind}
                setKind={setRepoKind}
                gitUrl={gitUrl}
                setGitUrl={setGitUrl}
                gitRef={gitRef}
                setGitRef={setGitRef}
                token={token}
                setToken={setToken}
                zip={zip}
                setZip={setZip}
                error={touched ? sourceProblem : null}
                servedGit={served.repository !== "missing"}
                servedZip={served.upload !== "missing"}
              />
              {mode === "modernize" ? (
                <Section title="What should improve?">
                  <p className="text-sm text-muted-foreground">
                    The run first builds, starts and tests your code as it is. The changed code must
                    pass what it passed, and every test that passed must still pass. This works for
                    Laravel, ASP.NET Core (a web project at the repository's root), FastAPI,
                    Express, NestJS, Next.js and React (Vite) code.
                  </p>
                  <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    {MODERNIZE_OPERATIONS.map((op) => (
                      <li key={op.value}>
                        <label className="flex items-center gap-2 rounded-md border border-border px-3 py-2 text-sm has-[:checked]:border-accent has-[:checked]:bg-accent-soft/60">
                          <input
                            type="checkbox"
                            className="size-4 accent-[#2563EB]"
                            checked={operations.has(op.value)}
                            onChange={(e) => {
                              setOperations((current) => {
                                const next = new Set(current);
                                if (e.target.checked) next.add(op.value);
                                else next.delete(op.value);
                                return next;
                              });
                            }}
                          />
                          {op.label}
                        </label>
                      </li>
                    ))}
                  </ul>
                </Section>
              ) : mode === "extend" ? (
                <Section title="What should the application gain?">
                  <p className="text-sm text-muted-foreground">
                    The run first builds, starts and tests your application as it is. The agents
                    then study the modules, screens, components and APIs the feature touches and
                    plan it inside your architecture, reusing your components and keeping your look.
                    Your existing tests must still pass. This works for Laravel, ASP.NET Core (a web
                    project at the repository&apos;s root), FastAPI, Express, NestJS, Next.js and
                    React (Vite) code.
                  </p>
                  <Field
                    label="Describe the feature"
                    hint={`Markdown. ${String(feature.length)} / ${String(FEATURE_MAX)} characters.`}
                  >
                    {(props) => (
                      <Textarea
                        {...props}
                        rows={7}
                        value={feature}
                        placeholder="Add an employee performance module: reviews, manager feedback, ratings and a report per department."
                        onChange={(e) => {
                          setFeature(e.target.value);
                        }}
                      />
                    )}
                  </Field>
                  <Documents files={files} setFiles={setFiles} />
                  <Field
                    label="What must not change (optional)"
                    hint="One per line: endpoints, screens or behaviour the change must leave as they are."
                  >
                    {(props) => (
                      <Textarea
                        {...props}
                        rows={3}
                        className="min-h-20"
                        value={keep}
                        placeholder="The public /api/employees contract"
                        onChange={(e) => {
                          setKeep(e.target.value);
                        }}
                      />
                    )}
                  </Field>
                </Section>
              ) : (
                <Section title="Migration">
                  <div className="flex flex-wrap gap-2" role="group" aria-label="Common migrations">
                    {MIGRATION_PRESETS.map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => {
                          setSource(preset.source);
                          setTarget(preset.target);
                        }}
                        className="rounded-full border border-border px-3 py-1 text-sm hover:border-accent hover:text-accent"
                      >
                        {preset.label}
                      </button>
                    ))}
                  </div>
                  <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
                    <div className="space-y-3">
                      <h3 className="text-sm font-semibold">From</h3>
                      <StackPicker value={source} onChange={setSource} idPrefix="source" />
                    </div>
                    <div className="space-y-3">
                      <h3 className="text-sm font-semibold">To</h3>
                      <StackPicker value={target} onChange={setTarget} idPrefix="target" />
                    </div>
                  </div>
                </Section>
              )}
              {mode === "extend" ? null : (
                <Section
                  title={
                    mode === "modernize"
                      ? "Notes for the team (optional)"
                      : "Migration requirements"
                  }
                >
                  <Field
                    label={
                      mode === "modernize"
                        ? "Anything the agents should know"
                        : "Behaviour to preserve, endpoints that must not change, data rules"
                    }
                  >
                    {(props) => (
                      <Textarea
                        {...props}
                        rows={5}
                        value={notes}
                        onChange={(e) => {
                          setNotes(e.target.value);
                        }}
                      />
                    )}
                  </Field>
                </Section>
              )}
            </>
          )}
        </div>

        <aside className="space-y-5 lg:sticky lg:top-4 lg:self-start">
          <Section title="Project">
            <Field
              label="Project name"
              error={fields.name ?? (touched && !name.trim() ? "Name the project" : undefined)}
            >
              {(props) => (
                <Input
                  {...props}
                  required
                  maxLength={120}
                  value={name}
                  onChange={(e) => {
                    setName(e.target.value);
                  }}
                />
              )}
            </Field>
            <Field label="Visibility" error={fields.visibility}>
              {(props) => (
                <Select
                  {...props}
                  value={visibility}
                  onChange={(e) => {
                    setVisibility(e.target.value as typeof visibility);
                  }}
                >
                  <option value="private">Private: invited members and org admins</option>
                  <option value="organization">Organization: everyone can view</option>
                </Select>
              )}
            </Field>
            <Field label="Models" hint="Which model tiers the agents use.">
              {(props) => (
                <Select
                  {...props}
                  value={aiMode}
                  onChange={(e) => {
                    setAiMode(e.target.value as typeof aiMode);
                  }}
                >
                  <option value="economy">Economy</option>
                  <option value="balanced">Balanced</option>
                  <option value="quality">Max quality</option>
                </Select>
              )}
            </Field>
            <Field label="Approvals">
              {(props) => (
                <Select
                  {...props}
                  value={autonomy}
                  onChange={(e) => {
                    setAutonomy(e.target.value as typeof autonomy);
                  }}
                >
                  <option value="supervised">Supervised: I approve the plan first</option>
                  <option value="autonomous">Autonomous: build without waiting</option>
                </Select>
              )}
            </Field>
            <Field label="AI budget in USD (optional)" error={fields.budget_usd}>
              {(props) => (
                <Input
                  {...props}
                  inputMode="decimal"
                  value={budget}
                  placeholder="25.00"
                  onChange={(e) => {
                    setBudget(e.target.value);
                  }}
                />
              )}
            </Field>
          </Section>

          <Section title="Summary">
            <p className="text-sm text-muted-foreground">
              {mode === "build"
                ? describeStack(stack)
                : mode === "migrate"
                  ? `${describeStack(source)} to ${describeStack(target)}`
                  : mode === "extend"
                    ? feature.trim()
                      ? `One feature, built into your application${constraints.length > 0 ? `; ${String(constraints.length)} thing${constraints.length === 1 ? "" : "s"} must not change` : ""}`
                      : "Describe the feature to add"
                    : `${String(operations.size)} goal${operations.size === 1 ? "" : "s"} selected`}
            </p>
            {mode === "build" ? (
              <fieldset className="space-y-2">
                <legend className="text-sm font-medium">How to start</legend>
                {START_CHOICES.map((choice) => {
                  const unserved =
                    (choice.id === "scope" && served.scope === "missing") ||
                    (choice.id === "build" && served.execute === "missing");
                  return (
                    <label key={choice.id} className="flex items-start gap-2 text-sm">
                      <input
                        type="radio"
                        name="start-with"
                        className="mt-0.5 size-4 accent-[#2563EB]"
                        checked={start === choice.id}
                        disabled={unserved}
                        onChange={() => {
                          setStartWith(choice.id);
                        }}
                      />
                      <span>
                        {choice.label}
                        {choice.id === "scope" ? (
                          <span className="ml-1 text-xs text-muted-foreground">(recommended)</span>
                        ) : null}
                        <span className="block text-xs text-muted-foreground">
                          {unserved ? "Not served by the API yet." : choice.hint}
                        </span>
                      </span>
                    </label>
                  );
                })}
              </fieldset>
            ) : null}
            {touched && problems.length > 0 ? (
              <ul className="space-y-1 text-sm text-destructive" aria-live="polite">
                {problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            ) : null}
            <Button
              type="submit"
              className="w-full bg-accent text-accent-foreground hover:bg-accent/90"
              disabled={create.isPending}
            >
              {mode === "extend"
                ? "Create and plan the feature"
                : mode !== "build" || startsNothing
                  ? "Create project"
                  : start === "scope"
                    ? "Create and propose the scope"
                    : "Create and start the factory"}
            </Button>
          </Section>
        </aside>
      </form>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-4 rounded-xl border border-border bg-card p-5">
      <h2 className="font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function StackPicker({
  value,
  onChange,
  idPrefix = "stack",
}: {
  value: StackChoice;
  onChange: (v: StackChoice) => void;
  idPrefix?: string;
}) {
  const set = (patch: Partial<StackChoice>) => {
    onChange({ ...value, ...patch });
  };
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2" id={idPrefix}>
      <Field label="Frontend">
        {(props) => (
          <Select
            {...props}
            value={value.frontend}
            onChange={(e) => {
              set({ frontend: e.target.value });
            }}
          >
            {FRONTENDS.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="Frontend language">
        {(props) => (
          <Select
            {...props}
            value={value.frontendLanguage}
            disabled={value.frontend === "none" || value.frontend === "blade"}
            onChange={(e) => {
              set({ frontendLanguage: e.target.value });
            }}
          >
            {FRONTEND_LANGUAGES.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="Backend">
        {(props) => (
          <Select
            {...props}
            value={value.backend}
            onChange={(e) => {
              set({ backend: e.target.value });
            }}
          >
            {BACKENDS.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
      <Field label="Database">
        {(props) => (
          <Select
            {...props}
            value={value.database}
            onChange={(e) => {
              set({ database: e.target.value });
            }}
          >
            {DATABASES.map((c) => (
              <option key={c.value} value={c.value}>
                {c.label}
              </option>
            ))}
          </Select>
        )}
      </Field>
    </div>
  );
}

function Documents({
  files,
  setFiles,
}: {
  files: File[];
  setFiles: (update: (current: File[]) => File[]) => void;
}) {
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">PRD and reference documents</p>
      <DropZone
        onFiles={(added) => {
          setFiles((current) => [...current, ...added]);
        }}
      />
      {files.length > 0 ? (
        <ul className="divide-y divide-border rounded-md border border-border text-sm">
          {files.map((file, index) => (
            <li key={`${file.name}-${String(index)}`} className="flex items-center gap-3 px-3 py-2">
              <FileText aria-hidden="true" className="size-4 text-muted-foreground" />
              <span className="flex-1 truncate">{file.name}</span>
              <span className="text-muted-foreground">{formatBytes(file.size)}</span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`Remove ${file.name}`}
                onClick={() => {
                  setFiles((current) => current.filter((_, i) => i !== index));
                }}
              >
                <Trash2 aria-hidden="true" className="size-4" />
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      {files.length > MAX_FILES ? (
        <p className="text-sm text-destructive">At most {MAX_FILES} files per upload.</p>
      ) : null}
    </div>
  );
}

interface SourceProps {
  orgId: string;
  kind: "git" | "zip";
  setKind: (k: "git" | "zip") => void;
  gitUrl: string;
  setGitUrl: (v: string) => void;
  gitRef: string;
  setGitRef: (v: string) => void;
  token: string;
  setToken: (v: string) => void;
  zip: File | null;
  setZip: (f: File | null) => void;
  error: string | null;
  servedGit: boolean;
  servedZip: boolean;
}

function SourceSection(p: SourceProps) {
  return (
    <Section title="Existing code">
      <div
        role="radiogroup"
        aria-label="Source"
        className="flex w-fit rounded-md border border-border"
      >
        {(["git", "zip"] as const).map((k) => (
          <button
            key={k}
            type="button"
            role="radio"
            aria-checked={p.kind === k}
            onClick={() => {
              p.setKind(k);
            }}
            className={cn("rounded-md px-3 py-1.5 text-sm", p.kind === k && "bg-muted font-medium")}
          >
            {k === "git" ? "Git repository" : "ZIP upload"}
          </button>
        ))}
      </div>
      {p.kind === "git" ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,1fr)_10rem]">
          <Field
            label="Repository URL"
            error={p.error ?? undefined}
            hint="GitHub, GitLab or any https Git host."
          >
            {(props) => (
              <Input
                {...props}
                value={p.gitUrl}
                placeholder="https://github.com/acme/legacy-shop.git"
                onChange={(e) => {
                  p.setGitUrl(e.target.value);
                }}
              />
            )}
          </Field>
          <BranchField
            orgId={p.orgId}
            url={p.gitUrl}
            token={p.token}
            value={p.gitRef}
            onChange={p.setGitRef}
          />
          <div className="sm:col-span-2">
            <Field
              label="Access token for private repositories (optional)"
              hint="Used for this clone only and never stored."
            >
              {(props) => (
                <Input
                  {...props}
                  type="password"
                  autoComplete="off"
                  value={p.token}
                  onChange={(e) => {
                    p.setToken(e.target.value);
                  }}
                />
              )}
            </Field>
          </div>
        </div>
      ) : (
        <Field
          label="Source ZIP"
          error={p.error ?? undefined}
          hint="Up to the platform's upload limit; secrets are scanned on import."
        >
          {(props) => (
            <Input
              {...props}
              type="file"
              accept=".zip,application/zip"
              onChange={(e) => {
                p.setZip(e.target.files?.[0] ?? null);
              }}
            />
          )}
        </Field>
      )}
      {(p.kind === "git" && !p.servedGit) || (p.kind === "zip" && !p.servedZip) ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Unplug aria-hidden="true" className="size-4 shrink-0" />
          The project is created now; importing the code turns on when the API serves repository
          import (P5).
        </p>
      ) : null}
    </Section>
  );
}

const STEP_ICON: Record<
  StepStatus,
  { icon: typeof CheckCircle2; className: string; label: string }
> = {
  running: { icon: Loader2, className: "animate-spin text-accent", label: "In progress" },
  done: { icon: CheckCircle2, className: "text-success", label: "Done" },
  failed: { icon: XCircle, className: "text-destructive", label: "Failed" },
  waiting: { icon: Unplug, className: "text-warning", label: "Waiting on backend" },
  skipped: { icon: CircleDashed, className: "text-muted-foreground", label: "Not run" },
};

function Progress({
  steps,
  project,
  running,
  onBack,
}: {
  steps: Step[];
  project: Project | null;
  running: boolean;
  onBack: () => void;
}) {
  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">
        {running ? "Setting up your project" : "Project set up"}
      </h1>
      <ol
        className="divide-y divide-border rounded-xl border border-border bg-card"
        aria-live="polite"
      >
        {steps.map((step) => {
          const look = STEP_ICON[step.status];
          const Icon = look.icon;
          return (
            <li key={step.id} className="flex items-start gap-3 px-5 py-4">
              <Icon aria-hidden="true" className={cn("mt-0.5 size-5 shrink-0", look.className)} />
              <div className="min-w-0 flex-1">
                <p className="font-medium">{step.label}</p>
                {step.detail ? (
                  <p className="text-sm text-muted-foreground">{step.detail}</p>
                ) : null}
              </div>
              <span className="shrink-0 text-xs text-muted-foreground">{look.label}</span>
            </li>
          );
        })}
      </ol>
      {!running ? (
        <div className="flex flex-wrap gap-3">
          {project ? (
            <>
              <Link
                to={projectUrl(project.id, "office")}
                className={cn(
                  buttonVariants(),
                  "bg-accent text-accent-foreground hover:bg-accent/90",
                )}
              >
                Open the Virtual Office
              </Link>
              <Link to={projectUrl(project.id)} className={buttonVariants({ variant: "outline" })}>
                Project overview
              </Link>
            </>
          ) : (
            <Button variant="outline" onClick={onBack}>
              Back to the form
            </Button>
          )}
        </div>
      ) : null}
    </div>
  );
}

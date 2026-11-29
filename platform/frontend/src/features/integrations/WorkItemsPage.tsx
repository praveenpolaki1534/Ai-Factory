/**
 * Work Items (17 §6): the project's bound project or board, its items pulled as requirements, the
 * mapping of the platform's states onto the tool's, and the history of what went back. Selected
 * items become a feature run: their stories plan it, and their status follows it.
 */
import {
  Copy,
  ExternalLink,
  Hammer,
  KanbanSquare,
  Link2Off,
  RefreshCw,
  Send,
  Webhook,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router";

import { canTry, useEndpoint } from "@/api/capabilities";
import { WaitingOnBackend } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select } from "@/components/ui/field";
import { projectUrl } from "@/app/shell/current-project";
import { canControlRuns } from "@/features/execution/queries";
import {
  BINDING_OP,
  type Binding,
  type ExternalItem,
  PLATFORM_STATES,
  providerLabel,
  type SyncEvent,
  useBinding,
  useBindingActions,
  useConnections,
  type Sent,
  useExport,
  useExportable,
  useHistory,
  useItems,
  REGISTERS_WEBHOOKS,
  DESIGN_PROVIDERS,
  type Registering,
  useRegistration,
  useWebhookActions,
  WEBHOOK_HELP,
} from "@/features/integrations/queries";
import { useProject } from "@/features/projects/queries";
import { useSession } from "@/features/session/org-context";
import { formatDateTime } from "@/lib/format";

export function WorkItemsPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId).data;
  const writer = canControlRuns(project?.my_role);
  const [pulling, setPulling] = useState(false);
  const { available, query } = useBinding(projectId, pulling);
  const binding = query.data;
  return (
    <div className="mx-auto max-w-5xl space-y-6 p-4 sm:p-6">
      <header>
        <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
          <KanbanSquare aria-hidden="true" className="size-6" />
          Work Items
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Items from your project-management tool, pulled as requirements. Build a few of them as a
          feature: their stories and acceptance criteria plan it, and they move to in progress and
          in review as it runs. Everything also works without a tool.
        </p>
      </header>
      {available === "missing" ? (
        <WaitingOnBackend
          operation={BINDING_OP}
          feature="Project-management integrations"
          phase="E5"
        />
      ) : query.isPending ? (
        <Skeleton className="h-40" />
      ) : query.isError ? (
        <ProblemAlert error={query.error} onRetry={() => void query.refetch()} />
      ) : binding?.bound ? (
        <Bound
          projectId={projectId}
          binding={binding}
          writer={writer}
          pulling={pulling}
          setPulling={setPulling}
        />
      ) : (
        <Unbound projectId={projectId} writer={writer} />
      )}
    </div>
  );
}

function Unbound({ projectId, writer }: { projectId: string; writer: boolean }) {
  const { org } = useSession();
  const { query } = useConnections(org?.id ?? "");
  const { bind } = useBindingActions(projectId);
  // Figma is connected for design references, not work items: it is never bound.
  const connected = (query.data?.items ?? []).filter(
    (c) => c.status === "connected" && !DESIGN_PROVIDERS.includes(c.provider),
  );
  const [connectionId, setConnectionId] = useState("");
  const [resourceId, setResourceId] = useState("");
  const chosen = connected.find((c) => c.id === connectionId) ?? connected[0];
  const resources = chosen?.resources ?? [];
  if (query.isPending) return <Skeleton className="h-32" />;
  if (connected.length === 0) {
    return (
      <EmptyState title="No connected tool">
        An owner or admin connects Jira, Azure DevOps, Linear, Trello or GitHub Projects in{" "}
        <Link to="/settings/integrations" className="underline">
          Settings → Integrations
        </Link>
        ; then bind this project to one of its projects or boards here.
      </EmptyState>
    );
  }
  return (
    <Card className="space-y-4">
      <h2 className="text-lg font-semibold">Bind this project</h2>
      {bind.error ? <ProblemAlert error={bind.error} /> : null}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <Field label="Connection">
          {(props) => (
            <Select
              {...props}
              value={chosen?.id ?? ""}
              onChange={(e) => {
                setConnectionId(e.target.value);
                setResourceId("");
              }}
            >
              {connected.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({providerLabel(c.provider)})
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Project or board">
          {(props) => (
            <Select
              {...props}
              value={resourceId}
              onChange={(e) => {
                setResourceId(e.target.value);
              }}
            >
              <option value="">Choose…</option>
              {resources.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.key ? `${r.name} (${r.key})` : r.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
      </div>
      <Button
        size="sm"
        disabled={!writer || !chosen || !resourceId || bind.isPending}
        title={writer ? undefined : "Only project editors and maintainers can bind"}
        onClick={() => {
          if (chosen) bind.mutate({ connection_id: chosen.id, resource_id: resourceId });
        }}
      >
        Bind and pull its items
      </Button>
    </Card>
  );
}

interface BoundProps {
  projectId: string;
  binding: Binding;
  writer: boolean;
  pulling: boolean;
  setPulling: (value: boolean) => void;
}

function Bound({ projectId, binding, writer, pulling, setPulling }: BoundProps) {
  const actions = useBindingActions(projectId);
  const items = useItems(projectId, true, pulling);
  const history = useHistory(projectId, true, pulling);
  // A pull is done when the history shows a newer pull than the one before it was asked for.
  const latestPull = history.data?.items.find((h) => h.action === "pull")?.id ?? null;
  const [pullBefore, setPullBefore] = useState<string | null>(null);
  useEffect(() => {
    if (pulling && latestPull !== pullBefore) setPulling(false);
  }, [pulling, latestPull, pullBefore, setPulling]);
  const stateName = (id: string | null | undefined) =>
    binding.states.find((s) => s.id === id)?.name ?? id ?? "";
  return (
    <>
      <Card className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <p className="font-medium">
              {binding.resource_name}{" "}
              <span className="font-normal text-muted-foreground">
                · {providerLabel(binding.provider ?? "")} · {binding.connection_name}
              </span>
            </p>
            <p className="text-xs text-muted-foreground">
              {binding.last_pulled_at
                ? `${String(binding.items)} items, pulled ${formatDateTime(binding.last_pulled_at)}`
                : "Pulling its items…"}
              {binding.last_pulled_at && binding.auto_pull_minutes > 0
                ? `; pulled again every ${String(binding.auto_pull_minutes)} minutes`
                : ""}
            </p>
          </div>
          {writer ? (
            <div className="flex flex-wrap gap-2">
              <Button
                size="sm"
                variant="outline"
                disabled={actions.pull.isPending || pulling}
                onClick={() => {
                  setPullBefore(latestPull);
                  actions.pull.mutate(undefined, {
                    onSuccess: () => {
                      setPulling(true);
                    },
                  });
                }}
              >
                <RefreshCw
                  aria-hidden="true"
                  className={pulling ? "size-4 animate-spin" : "size-4"}
                />
                {pulling ? "Pulling…" : "Pull now"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={actions.unbind.isPending}
                onClick={() => {
                  if (window.confirm("Unbind this project? What was pulled stays.")) {
                    actions.unbind.mutate();
                  }
                }}
              >
                <Link2Off aria-hidden="true" className="size-4" />
                Unbind
              </Button>
            </div>
          ) : null}
        </div>
        {actions.pull.error ? <ProblemAlert error={actions.pull.error} /> : null}
        {binding.states.length > 0 ? (
          <StatusMapping projectId={projectId} binding={binding} writer={writer} />
        ) : null}
        <InstantUpdates projectId={projectId} binding={binding} writer={writer} />
      </Card>
      <ItemsTable
        projectId={projectId}
        items={items.data?.items}
        writer={writer}
        loading={items.isPending}
      />
      <SendStories
        projectId={projectId}
        tool={providerLabel(binding.provider ?? "")}
        writer={writer}
      />
      <History events={history.data?.items ?? []} stateName={stateName} />
    </>
  );
}

function StatusMapping({
  projectId,
  binding,
  writer,
}: {
  projectId: string;
  binding: Binding;
  writer: boolean;
}) {
  const { bind } = useBindingActions(projectId);
  const [draft, setDraft] = useState<Record<string, string | null>>(binding.status_map);
  const changed = PLATFORM_STATES.some(
    (s) => (draft[s.id] ?? null) !== (binding.status_map[s.id] ?? null),
  );
  return (
    <div className="space-y-2 border-t border-border pt-3">
      <p className="text-sm font-medium">Where items go</p>
      {bind.error ? <ProblemAlert error={bind.error} /> : null}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {PLATFORM_STATES.map((state) => (
          <Field key={state.id} label={`${state.label} (${state.detail})`}>
            {(props) => (
              <Select
                {...props}
                disabled={!writer}
                value={draft[state.id] ?? ""}
                onChange={(e) => {
                  setDraft({ ...draft, [state.id]: e.target.value || null });
                }}
              >
                <option value="">Leave where it is</option>
                {binding.states.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        ))}
      </div>
      {writer && changed ? (
        <Button
          size="sm"
          disabled={bind.isPending}
          onClick={() => {
            bind.mutate({
              connection_id: binding.connection_id ?? "",
              resource_id: binding.resource_id ?? "",
              status_map: draft,
            });
          }}
        >
          Save the mapping
        </Button>
      ) : null}
    </div>
  );
}

function ItemsTable({
  projectId,
  items,
  writer,
  loading,
}: {
  projectId: string;
  items: ExternalItem[] | undefined;
  writer: boolean;
  loading: boolean;
}) {
  const navigate = useNavigate();
  const { build } = useBindingActions(projectId);
  const featureServed = canTry(useEndpoint("POST /api/v1/projects/{project_id}/features"));
  const [selected, setSelected] = useState<Set<string>>(new Set());
  if (loading) return <Skeleton className="h-40" />;
  if (!items || items.length === 0) {
    return <EmptyState title="No items yet">They appear here once the pull is done.</EmptyState>;
  }
  const chosen = items.filter((i) => selected.has(i.id));
  const toggle = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };
  return (
    <section aria-label="Items" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Items</h2>
        {writer && featureServed ? (
          <Button
            size="sm"
            disabled={chosen.length === 0 || chosen.length > 20 || build.isPending}
            onClick={() => {
              build.mutate(chosen, {
                onSuccess: () => {
                  void navigate(projectUrl(projectId, "office"));
                },
              });
            }}
          >
            <Hammer aria-hidden="true" className="size-4" />
            {build.isPending ? "Starting…" : `Build ${String(chosen.length)} as a feature`}
          </Button>
        ) : null}
      </div>
      {build.error ? <ProblemAlert error={build.error} /> : null}
      <div className="overflow-x-auto rounded-md border border-border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
            <tr>
              <th className="w-8 p-2">
                <span className="sr-only">Select</span>
              </th>
              <th className="p-2">Item</th>
              <th className="p-2">Title</th>
              <th className="p-2">Status</th>
              <th className="p-2">Requirement</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.id} className="border-t border-border">
                <td className="p-2">
                  <input
                    type="checkbox"
                    aria-label={`Select ${item.key}`}
                    disabled={!writer || item.quarantined}
                    checked={selected.has(item.id)}
                    onChange={() => {
                      toggle(item.id);
                    }}
                  />
                </td>
                <td className="whitespace-nowrap p-2">
                  {item.url ? (
                    <a
                      href={item.url}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline"
                    >
                      {item.key}
                      <ExternalLink aria-hidden="true" className="size-3" />
                    </a>
                  ) : (
                    item.key
                  )}
                  <span className="ml-1 text-xs text-muted-foreground">{item.item_type}</span>
                </td>
                <td className="p-2">{item.title}</td>
                <td className="p-2">{item.status ?? "–"}</td>
                <td className="p-2">
                  {item.quarantined ? (
                    <StatusBadge tone="warn" label="Held: possible prompt injection" />
                  ) : (
                    (item.req_key ?? "–")
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** What a comment sent to the tool was about: a run, a push, or a rejected requirement. */
function commentNote(state: string | null): string {
  if (!state) return "";
  if (state === "rejected") return ": rejected here";
  if (state.startsWith("pushed:")) return `: pushed to ${state.slice("pushed:".length)}`;
  return ` (run ${state})`;
}

const ACTIONS: Record<SyncEvent["action"], string> = {
  pull: "Pulled",
  transition: "Moved",
  comment: "Commented on",
  create: "Created",
};

/** The project's own stories, sent to the tool as new items (E8): their status then follows
 * the runs that build them, as a pulled item's does. */
function SendStories({
  projectId,
  tool,
  writer,
}: {
  projectId: string;
  tool: string;
  writer: boolean;
}) {
  const [sent, setSent] = useState<Sent | null>(null);
  const exportable = useExportable(projectId, true, sent);
  const send = useExport(projectId);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const items = exportable.data?.items ?? [];
  const pending = sent ? sent.ids.filter((id) => items.some((i) => i.id === id)) : [];
  if (exportable.isPending || items.length === 0) return null;
  const toggle = (id: string) => {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setChosen(next);
  };
  const picked = items.filter((i) => chosen.has(i.id));
  return (
    <section aria-label="Send stories" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">Stories {tool} does not have</h2>
          <p className="text-sm text-muted-foreground">
            Written here, for example by the requirements analyst for a feature. Sent ones become
            items in {tool}, with their acceptance criteria.
          </p>
        </div>
        {writer ? (
          <Button
            size="sm"
            disabled={picked.length === 0 || picked.length > 20 || send.isPending}
            onClick={() => {
              const ids = picked.map((i) => i.id);
              send.mutate(ids, {
                onSuccess: () => {
                  setSent({ ids, at: Date.now() });
                  setChosen(new Set());
                },
              });
            }}
          >
            <Send aria-hidden="true" className="size-4" />
            {`Send ${String(picked.length)} to ${tool}`}
          </Button>
        ) : null}
      </div>
      {send.error ? <ProblemAlert error={send.error} /> : null}
      {pending.length > 0 ? (
        <p role="status" className="text-sm text-muted-foreground">
          Sent {pending.length} to {tool}: they leave this list once created, and a failure shows in
          the history.
        </p>
      ) : null}
      <ul className="divide-y divide-border rounded-md border border-border text-sm">
        {items.map((item) => (
          <li key={item.id} className="flex items-center gap-2 p-2">
            <input
              type="checkbox"
              aria-label={`Send ${item.req_key}`}
              disabled={!writer || pending.includes(item.id)}
              checked={chosen.has(item.id)}
              onChange={() => {
                toggle(item.id);
              }}
            />
            <span className="font-mono text-xs text-muted-foreground">{item.req_key}</span>
            <span className="flex-1">{item.title}</span>
            <span className="text-xs text-muted-foreground">
              {item.criteria} criteri{item.criteria === 1 ? "on" : "a"}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function History({
  events,
  stateName,
}: {
  events: SyncEvent[];
  stateName: (id: string | null) => string;
}) {
  if (events.length === 0) return null;
  return (
    <section aria-label="History" className="space-y-2">
      <h2 className="text-lg font-semibold">History</h2>
      <ul className="divide-y divide-border rounded-md border border-border text-sm">
        {events.map((event) => {
          const text = (key: string) => {
            const value = event.detail[key];
            return typeof value === "string" ? value : "";
          };
          const count = (key: string) => {
            const value = event.detail[key];
            return String(typeof value === "number" ? value : 0);
          };
          const what =
            event.action === "pull"
              ? `${count("items")} items: ${count("created")} new, ${count("updated")} changed, ${count("held")} held`
              : event.action === "transition"
                ? `${event.item_key ?? ""} to ${stateName(event.state)}`
                : event.action === "create"
                  ? `${event.item_key ?? ""} from ${text("requirement")}`
                  : `${event.item_key ?? ""}${commentNote(event.state)}`;
          return (
            <li key={event.id} className="flex flex-wrap items-center justify-between gap-2 p-2">
              <span>
                {ACTIONS[event.action]} {what}
                {event.error ? <span className="text-destructive"> · {event.error}</span> : null}
              </span>
              <span className="flex items-center gap-2 text-xs text-muted-foreground">
                <StatusBadge
                  tone={
                    event.outcome === "ok" ? "ok" : event.outcome === "failed" ? "fail" : "idle"
                  }
                  label={event.outcome}
                />
                {formatDateTime(event.created_at)}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** A webhook URL the tool calls when its items change (E9): each call queues a pull. It needs
 * AI Factory reachable from the internet; the scheduled pull covers the rest. */
function InstantUpdates({
  projectId,
  binding,
  writer,
}: {
  projectId: string;
  binding: Binding;
  writer: boolean;
}) {
  const { create, remove, register } = useWebhookActions(projectId);
  const [asked, setAsked] = useState<Registering | null>(null);
  useRegistration(projectId, asked);
  const registering =
    asked !== null &&
    !binding.webhook_error &&
    (binding.webhook_registered_at ?? null) === asked.before;
  const [shown, setShown] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const tool = providerLabel(binding.provider ?? "");
  const on = binding.webhook_created_at !== null && binding.webhook_created_at !== undefined;
  const make = () => {
    create.mutate(undefined, {
      onSuccess: (made) => {
        setShown(made.url);
        setCopied(false);
      },
    });
  };
  return (
    <div
      className="space-y-2 border-t border-border pt-3"
      aria-label="Instant updates"
      role="region"
    >
      <p className="flex items-center gap-2 text-sm font-medium">
        <Webhook aria-hidden="true" className="size-4" />
        Instant updates
      </p>
      {create.error ? <ProblemAlert error={create.error} /> : null}
      {register.error ? <ProblemAlert error={register.error} /> : null}
      {registering ? (
        <p role="status" className="text-sm text-muted-foreground">
          Registering the webhook in {tool}…
        </p>
      ) : null}
      {!registering && binding.webhook_error ? (
        <p role="alert" className="text-sm text-destructive">
          {tool} did not take the webhook: {binding.webhook_error}. Make a URL and paste it there
          instead.
        </p>
      ) : null}
      {remove.error ? <ProblemAlert error={remove.error} /> : null}
      {shown ? (
        <div className="space-y-2 rounded-md border border-border p-3">
          <p className="text-sm">
            Paste this URL into {tool}. It is shown once; make a new one if it is lost.
          </p>
          <div className="flex gap-2">
            <Input aria-label="Webhook URL" readOnly value={shown} className="font-mono text-xs" />
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                void navigator.clipboard.writeText(shown).then(() => {
                  setCopied(true);
                });
              }}
            >
              <Copy aria-hidden="true" className="size-4" />
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">{WEBHOOK_HELP[binding.provider ?? ""]}</p>
        </div>
      ) : null}
      {on ? (
        <p className="text-sm text-muted-foreground">
          {binding.webhook_registered && binding.webhook_registered_at
            ? `Registered in ${tool} ${formatDateTime(binding.webhook_registered_at)}: `
            : ""}
          {tool} can call AI Factory when its items change.{" "}
          {binding.webhook_calls > 0 && binding.last_webhook_at
            ? `${String(binding.webhook_calls)} call${binding.webhook_calls === 1 ? "" : "s"}, the last ${formatDateTime(binding.last_webhook_at)}.`
            : "No call yet."}
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">
          Get {tool}'s changes as they happen: it calls a webhook URL, and each call pulls the
          items. AI Factory must be reachable from the internet; otherwise the scheduled pull keeps
          them in sync.
        </p>
      )}
      {writer ? (
        <div className="flex flex-wrap gap-2">
          {REGISTERS_WEBHOOKS.has(binding.provider ?? "") ? (
            <Button
              size="sm"
              disabled={register.isPending || registering}
              onClick={() => {
                const before = binding.webhook_registered_at ?? null;
                register.mutate(undefined, {
                  onSuccess: () => {
                    setShown(null);
                    setAsked({ before, at: Date.now() });
                  },
                });
              }}
            >
              Register it in {tool}
            </Button>
          ) : null}
          <Button size="sm" variant="outline" disabled={create.isPending} onClick={make}>
            {on ? "Make a new URL" : "Make a webhook URL"}
          </Button>
          {on ? (
            <Button
              size="sm"
              variant="ghost"
              disabled={remove.isPending}
              onClick={() => {
                remove.mutate(undefined, {
                  onSuccess: () => {
                    setShown(null);
                  },
                });
              }}
            >
              Turn off
            </Button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

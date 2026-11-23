/**
 * Organization playbooks (FR-PLG-05, 13 §2.2a; backend P10 slices 3 and 11): the organization's
 * own instructions for an agent role, its conventions or review checklist.
 *
 * Every version is scanned for prompt injection when it is written: a critical finding blocks it
 * for good, warnings must be acknowledged before it is activated. Activating a version retires the
 * one active for the same role and name. The `orchestrator` role's playbooks reach the planner and
 * run triage. Owners and admins write and activate; everyone in the organization reads.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookText, Power, PowerOff } from "lucide-react";
import { type SubmitEvent, useMemo, useState } from "react";

import { api, ApiProblem, call, type Schemas } from "@/api/http";
import { EndpointGate } from "@/components/EndpointGate";
import { EmptyState, ProblemAlert, Skeleton, StatusBadge, type Tone } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, Field, Input, Select, Textarea } from "@/components/ui/field";
import { groupPlaybooks, MAX_CHARS, scanOf, type Verdict } from "@/features/playbooks/playbooks";
import { useSession } from "@/features/session/org-context";
import { canManage } from "@/features/session/queries";

type Playbook = Schemas["PlaybookOut"];

const STATUS_TONE: Record<Playbook["status"], Tone> = {
  active: "ok",
  scanned: "idle",
  blocked: "fail",
  retired: "idle",
};

const VERDICT_TONE: Record<Verdict, Tone> = { clean: "ok", warning: "warn", critical: "fail" };

export function PlaybooksPage() {
  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold md:text-[1.75rem]">
          <BookText aria-hidden="true" className="size-6 text-accent" />
          Playbooks
        </h1>
        <p className="mt-1 text-sm text-muted-foreground">
          Your organization’s own instructions for an agent role. Each version is checked for prompt
          injection before anyone can switch it on; the platform’s rules always come first.
        </p>
      </div>
      <EndpointGate
        operation="GET /api/v1/orgs/{org_id}/playbooks"
        feature="Organization playbooks"
        phase="P10"
      >
        <Playbooks />
      </EndpointGate>
    </div>
  );
}

function Playbooks() {
  const { org } = useSession();
  const orgId = org?.id ?? "";
  const manager = canManage(org?.role);
  const client = useQueryClient();
  const key = ["playbooks", orgId] as const;
  const playbooks = useQuery({
    queryKey: key,
    enabled: Boolean(orgId),
    queryFn: ({ signal }) =>
      call(
        api.GET("/api/v1/orgs/{org_id}/playbooks", { params: { path: { org_id: orgId } }, signal }),
      ),
  });
  const refresh = () => client.invalidateQueries({ queryKey: key });
  const groups = useMemo(() => groupPlaybooks(playbooks.data?.items ?? []), [playbooks.data]);

  return (
    <>
      {manager ? <NewVersionForm orgId={orgId} onCreated={refresh} /> : null}
      {playbooks.isPending ? (
        <Skeleton className="h-32" />
      ) : playbooks.isError ? (
        <ProblemAlert error={playbooks.error} onRetry={() => void playbooks.refetch()} />
      ) : groups.length === 0 ? (
        <EmptyState title="No playbooks yet">
          {manager
            ? "Write one above: your conventions or review checklist for a role."
            : "An owner or admin of the organization can add one."}
        </EmptyState>
      ) : (
        <ul className="space-y-4" aria-label="Playbooks">
          {groups.map((group) => (
            <li key={group.key}>
              <Card className="space-y-3">
                <h2 className="font-mono text-sm font-semibold">{group.key}</h2>
                <ul className="divide-y divide-border rounded-md border border-border">
                  {group.versions.map((playbook) => (
                    <VersionRow
                      key={playbook.id}
                      playbook={playbook}
                      orgId={orgId}
                      manager={manager}
                      onChanged={refresh}
                    />
                  ))}
                </ul>
              </Card>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function VersionRow({
  playbook,
  orgId,
  manager,
  onChanged,
}: {
  playbook: Playbook;
  orgId: string;
  manager: boolean;
  onChanged: () => Promise<void>;
}) {
  const { verdict, findings } = scanOf(playbook);
  const [acknowledged, setAcknowledged] = useState(false);
  const path = { org_id: orgId, playbook_id: playbook.id };
  const activate = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/playbooks/{playbook_id}/activate", {
          params: { path },
          body: { acknowledge_warnings: acknowledged },
        }),
      ),
    onSettled: onChanged,
  });
  const retire = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/orgs/{org_id}/playbooks/{playbook_id}/retire", { params: { path } })),
    onSettled: onChanged,
  });
  const label = `version ${String(playbook.version)}`;
  return (
    <li className="space-y-2 px-3 py-3 text-sm" aria-label={`${playbook.name} ${label}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">v{playbook.version}</span>
        <StatusBadge tone={STATUS_TONE[playbook.status]} label={playbook.status} />
        <StatusBadge tone={VERDICT_TONE[verdict]} label={`scan: ${verdict}`} />
        <span className="text-muted-foreground">
          written {new Date(playbook.created_at).toLocaleString()}
          {playbook.activated_at
            ? `, active since ${new Date(playbook.activated_at).toLocaleString()}`
            : ""}
        </span>
        <span className="flex-1" />
        {manager && playbook.status === "scanned" ? (
          <Button
            size="sm"
            disabled={activate.isPending || (verdict === "warning" && !acknowledged)}
            onClick={() => {
              activate.mutate();
            }}
          >
            <Power aria-hidden="true" className="size-4" />
            {activate.isPending ? "Activating…" : "Activate"}
          </Button>
        ) : null}
        {manager && playbook.status === "active" ? (
          <Button
            size="sm"
            variant="ghost"
            disabled={retire.isPending}
            onClick={() => {
              if (window.confirm(`Stop giving ${playbook.name} ${label} to agents?`)) {
                retire.mutate();
              }
            }}
          >
            <PowerOff aria-hidden="true" className="size-4" />
            Retire
          </Button>
        ) : null}
      </div>
      {findings.length > 0 ? (
        <ul className="space-y-1" aria-label={`Scan findings for ${label}`}>
          {findings.map((finding, index) => (
            <li
              key={`${String(index)}-${finding.description}`}
              className={
                finding.severity === "CRITICAL"
                  ? "text-destructive"
                  : "text-amber-700 dark:text-amber-400"
              }
            >
              {finding.severity === "CRITICAL" ? "Blocked: " : "Warning: "}
              {finding.description}
              {finding.line !== null ? ` (line ${String(finding.line)})` : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {playbook.status === "blocked" ? (
        <p className="text-muted-foreground">
          This version can never be switched on. Write a new version without the flagged text.
        </p>
      ) : null}
      {manager && playbook.status === "scanned" && verdict === "warning" ? (
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={acknowledged}
            onChange={(e) => {
              setAcknowledged(e.target.checked);
            }}
          />
          I have read the warnings and want agents to follow this version.
        </label>
      ) : null}
      {activate.error ? <ProblemAlert error={activate.error} /> : null}
      {retire.error ? <ProblemAlert error={retire.error} /> : null}
      <details>
        <summary className="cursor-pointer text-muted-foreground">Show the text</summary>
        <pre className="mt-2 max-h-80 overflow-auto rounded-md bg-muted p-3 text-xs whitespace-pre-wrap">
          {playbook.content}
        </pre>
      </details>
    </li>
  );
}

function NewVersionForm({ orgId, onCreated }: { orgId: string; onCreated: () => Promise<void> }) {
  const [role, setRole] = useState("");
  const [name, setName] = useState("");
  const [content, setContent] = useState("");
  const roles = useQuery({
    queryKey: ["agent-definitions"],
    queryFn: ({ signal }) => call(api.GET("/api/v1/agents/definitions", { signal })),
    staleTime: 300_000,
  });
  const create = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/playbooks", {
          params: { path: { org_id: orgId } },
          body: { role, name: name.trim(), content },
        }),
      ),
    onSuccess: async () => {
      setContent("");
      await onCreated();
    },
  });
  const fields = create.error instanceof ApiProblem ? create.error.fieldErrors() : {};
  const created = create.data;
  const onSubmit = (event: SubmitEvent) => {
    event.preventDefault();
    create.mutate();
  };
  return (
    <Card>
      <h2 className="mb-1 text-lg font-semibold">Add a version</h2>
      <p className="mb-4 text-sm text-muted-foreground">
        A new name starts a playbook; an existing role and name adds its next version. Nothing
        changes for agents until a version is activated.
      </p>
      <form
        aria-label="Add a playbook version"
        className="space-y-3"
        onSubmit={onSubmit}
        noValidate
      >
        {create.error && !Object.keys(fields).length ? <ProblemAlert error={create.error} /> : null}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="Agent role" error={fields.role}>
            {(props) => (
              <Select
                {...props}
                value={role}
                onChange={(e) => {
                  setRole(e.target.value);
                }}
              >
                <option value="">Choose a role…</option>
                {(roles.data?.items ?? []).map((definition) => (
                  <option key={definition.role} value={definition.role}>
                    {definition.name} ({definition.role})
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Field label="Name" error={fields.name} hint="Lower case, digits and hyphens.">
            {(props) => (
              <Input
                {...props}
                value={name}
                placeholder="conventions"
                onChange={(e) => {
                  setName(e.target.value);
                }}
              />
            )}
          </Field>
        </div>
        {roles.isError ? <ProblemAlert error={roles.error} /> : null}
        <Field
          label="Instructions"
          error={fields.content}
          hint={`${String(content.length)} of ${String(MAX_CHARS)} characters`}
        >
          {(props) => (
            <Textarea
              {...props}
              rows={8}
              value={content}
              maxLength={MAX_CHARS}
              onChange={(e) => {
                setContent(e.target.value);
              }}
            />
          )}
        </Field>
        <Button
          type="submit"
          disabled={create.isPending || !role || !name.trim() || !content.trim()}
        >
          {create.isPending ? "Checking…" : "Check and save"}
        </Button>
      </form>
      {created ? (
        <p role="status" className="mt-3 text-sm">
          Saved {created.role} / {created.name} v{created.version}:{" "}
          {created.status === "blocked"
            ? "blocked by the injection check. It can never be activated."
            : scanOf(created).verdict === "warning"
              ? "it has warnings to read before you activate it."
              : "the check found nothing. Activate it below when ready."}
        </p>
      ) : null}
    </Card>
  );
}

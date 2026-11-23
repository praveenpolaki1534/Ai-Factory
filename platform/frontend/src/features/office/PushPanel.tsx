import { ExternalLink, GitBranch, Loader2, Upload } from "lucide-react";
import { useState } from "react";

import { ApiProblem } from "@/api/http";
import { ProblemAlert } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";
import {
  defaultBranch,
  isUnderWay,
  useImportedFromGit,
  usePush,
  usePushStatus,
} from "@/features/office/push";
import { useProject } from "@/features/projects/queries";

interface Props {
  projectId: string;
  runId: string;
  runNo: number;
}

/** A completed extend feature's way back to its repository (17 §5.4): a new branch with every
 * change since the import, on the commit it was imported from, ready for a pull request. Only a
 * maintainer pushes, with a token used for this push alone. */
export function PushPanel({ projectId, runId, runNo }: Props) {
  const project = useProject(projectId).data;
  const fromGit = useImportedFromGit(projectId);
  const shown = project?.mode === "extend" && fromGit;
  const { served, status } = usePushStatus(projectId, runId, shown);
  const push = usePush(projectId, runId);
  const [open, setOpen] = useState(false);
  const [branch, setBranch] = useState("");
  const [username, setUsername] = useState("");
  const [token, setToken] = useState("");
  const [includeContext, setIncludeContext] = useState(false);
  const [latest, setLatest] = useState(false);
  if (!shown || !served) return null;
  const current = status.data;
  const maintainer = project.my_role === "maintainer";
  const fields = push.error instanceof ApiProblem ? push.error.fieldErrors() : {};
  const underWay = isUnderWay(current?.status);
  const submit = () => {
    if (!token) return;
    push.mutate(
      {
        branch: branch.trim() || null,
        username: username.trim() || null,
        token,
        include_context: includeContext,
        onto: latest ? "latest" : "imported",
      },
      {
        onSettled: () => {
          setToken(""); // never kept once sent, whatever the answer
        },
        onSuccess: () => {
          setOpen(false);
        },
      },
    );
  };
  return (
    <div
      aria-label="Push to repository"
      role="region"
      className="space-y-2 border-t border-border pt-3"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-medium">Source repository</p>
          <p className="text-xs text-muted-foreground">
            Every change since the import, as a new branch on the commit it was imported from.
          </p>
        </div>
        {!underWay && current?.status !== "pushed" && !open ? (
          <Button
            size="sm"
            variant="outline"
            disabled={!maintainer}
            title={maintainer ? undefined : "Only project maintainers can push"}
            onClick={() => {
              setOpen(true);
            }}
          >
            <Upload aria-hidden="true" className="size-4" />
            {current?.status === "failed" ? "Push again" : "Push to a branch"}
          </Button>
        ) : null}
      </div>
      {status.isError ? <ProblemAlert error={status.error} /> : null}
      {underWay && current ? (
        <p className="flex items-center gap-2 text-muted-foreground">
          <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          Pushing to <code className="text-xs">{current.branch}</code>…
        </p>
      ) : null}
      {current?.status === "pushed" ? (
        <div className="flex flex-wrap items-center gap-2">
          <GitBranch aria-hidden="true" className="size-4 text-muted-foreground" />
          <span>
            Pushed to <code className="text-xs">{current.branch}</code>
            {current.commit ? (
              <span className="text-muted-foreground"> ({current.commit.slice(0, 7)})</span>
            ) : null}
          </span>
          {current.compare_url ? (
            <a
              href={current.compare_url}
              target="_blank"
              rel="noreferrer noopener"
              className="inline-flex items-center gap-1 text-primary underline-offset-4 hover:underline"
            >
              Open a pull request
              <ExternalLink aria-hidden="true" className="size-3" />
            </a>
          ) : null}
        </div>
      ) : null}
      {current?.status === "failed" && !open ? (
        <p role="alert" className="text-destructive">
          The push failed: {current.error ?? "no reason was given"}.
        </p>
      ) : null}
      {open ? (
        <form
          className="space-y-3 rounded-md border border-border p-3"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
        >
          {push.error && Object.keys(fields).length === 0 ? (
            <ProblemAlert error={push.error} />
          ) : null}
          <Field
            label="New branch"
            error={fields.branch}
            hint="A branch that does not exist yet; an existing one is never overwritten."
          >
            {(props) => (
              <Input
                {...props}
                value={branch}
                placeholder={defaultBranch(runNo)}
                onChange={(e) => {
                  setBranch(e.target.value);
                }}
              />
            )}
          </Field>
          <Field
            label="Access token"
            error={fields.token}
            hint="One that can write to the repository. Used for this push only, never stored."
          >
            {(props) => (
              <Input
                {...props}
                type="password"
                autoComplete="off"
                value={token}
                onChange={(e) => {
                  setToken(e.target.value);
                }}
              />
            )}
          </Field>
          <Field
            label="User name (optional)"
            error={fields.username}
            hint="Only for providers that need one with the token."
          >
            {(props) => (
              <Input
                {...props}
                autoComplete="off"
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value);
                }}
              />
            )}
          </Field>
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={includeContext}
              onChange={(e) => {
                setIncludeContext(e.target.checked);
              }}
            />
            Include <code className="text-xs">.ai-factory/</code> (the knowledge base and plans)
          </label>
          <label className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={latest}
              onChange={(e) => {
                setLatest(e.target.checked);
              }}
            />
            <span>
              Build the branch on the repository's latest code, merging the change in, instead of
              the commit it was imported from. Use it when the repository moved on; a change that
              conflicts is refused.
            </span>
          </label>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" size="sm" disabled={push.isPending || !token}>
              {push.isPending ? "Pushing…" : "Push"}
            </Button>
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setOpen(false);
                setToken("");
              }}
            >
              Cancel
            </Button>
          </div>
        </form>
      ) : null}
    </div>
  );
}

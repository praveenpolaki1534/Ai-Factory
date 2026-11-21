/**
 * The import form's branch: typed, or picked from the repository's branches (17 §4, E6). The
 * list comes from the Git host's API (GitHub, GitLab, Bitbucket) through the platform, with the
 * access token when one is given; the token is used for that request only.
 */
import { useMutation } from "@tanstack/react-query";
import { GitBranch, Loader2 } from "lucide-react";
import { useId } from "react";

import { canTry, useEndpoint } from "@/api/capabilities";
import { api, ApiProblem, call } from "@/api/http";
import { Button } from "@/components/ui/button";
import { Field, Input } from "@/components/ui/field";

interface Props {
  orgId: string;
  url: string;
  token: string;
  value: string;
  onChange: (value: string) => void;
}

/** The branch the form starts with, which a listed default replaces. */
const INITIAL = new Set(["", "main"]);

export function BranchField({ orgId, url, token, value, onChange }: Props) {
  const listId = useId();
  const served = canTry(useEndpoint("POST /api/v1/orgs/{org_id}/git/branches"));
  const listing = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/orgs/{org_id}/git/branches", {
          params: { path: { org_id: orgId } },
          body: { url: url.trim(), token: token || null },
        }),
      ),
    onSuccess: (found) => {
      if (found.default_branch && INITIAL.has(value.trim())) onChange(found.default_branch);
    },
  });
  const found = listing.data;
  const error =
    listing.error instanceof ApiProblem
      ? listing.error.message
      : listing.error
        ? "The branches could not be listed."
        : undefined;
  const hint = found
    ? `${String(found.branches.length)}${found.truncated ? "+" : ""} branch${
        found.branches.length === 1 ? "" : "es"
      }${found.default_branch ? `; the default is ${found.default_branch}` : ""}.`
    : undefined;
  return (
    <div className="space-y-1.5">
      <Field label="Branch or tag" error={error} hint={hint}>
        {(props) => (
          <Input
            {...props}
            list={found ? listId : undefined}
            value={value}
            onChange={(e) => {
              onChange(e.target.value);
            }}
          />
        )}
      </Field>
      {found ? (
        <datalist id={listId}>
          {found.branches.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
      ) : null}
      {served && orgId ? (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={!url.trim() || listing.isPending}
          onClick={() => {
            listing.mutate();
          }}
        >
          {listing.isPending ? (
            <Loader2 aria-hidden="true" className="size-4 animate-spin" />
          ) : (
            <GitBranch aria-hidden="true" className="size-4" />
          )}
          List branches
        </Button>
      ) : null}
    </div>
  );
}

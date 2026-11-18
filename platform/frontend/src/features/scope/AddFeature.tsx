import { useQueryClient } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useEffect, useId, useState } from "react";

import { StatusBadge } from "@/components/status";
import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Select, Textarea } from "@/components/ui/field";
import { readableProblem, type Scope, scopeKeys } from "@/features/scope/queries";
import {
  type FeatureRequest,
  MAX_REQUEST_CHARS,
  useAskForFeature,
  useFeatureRequest,
} from "@/features/scope/requests";
import { MAX_RELEASE, releaseLabel } from "@/features/scope/scope-totals";
import { ACCENT } from "@/features/scope/styles";

/** The header's button that opens the panel. */
export function AddFeatureButton({ onClick }: { onClick: () => void }) {
  return (
    <Button size="sm" variant="outline" onClick={onClick}>
      <Plus aria-hidden="true" className="size-4" /> Add a feature
    </Button>
  );
}

interface AddFeatureProps {
  projectId: string;
  scope: Scope;
  /** Module keys to names, to say where a new feature went. */
  moduleNames: ReadonlyMap<string, string>;
  /** Show the feature the request added or changed. */
  onShow: (itemId: string) => void;
  /** The scope changed this feature: forget any choice the page made for it. */
  onChanged: (itemId: string) => void;
  onClose: () => void;
}

/**
 * A feature in the person's own words. The analyst checks the scope first, so nothing is added
 * twice: a feature that does it already is shown (and chosen if it was left out), a related one
 * gains the new behaviour, and only what is new becomes a new feature.
 */
export function AddFeaturePanel({
  projectId,
  scope,
  moduleNames,
  onShow,
  onChanged,
  onClose,
}: AddFeatureProps) {
  const client = useQueryClient();
  const ask = useAskForFeature(projectId);
  const [text, setText] = useState("");
  const [release, setRelease] = useState("");
  const [requestId, setRequestId] = useState<number | null>(null);
  const request = useFeatureRequest(projectId, requestId);
  const outcome = request.data;
  const textId = useId();
  const releaseId = useId();
  // Releases a build has started are fixed: a feature goes after them.
  const first = scope.status === "approved" ? scope.built_through + 1 : 1;
  const releases = Array.from(
    { length: Math.max(0, MAX_RELEASE - first + 1) },
    (_, index) => first + index,
  );

  const settled = outcome !== undefined && outcome.status !== "checking";
  const changedItem = outcome?.status === "done" ? (outcome.item_id ?? null) : null;
  useEffect(() => {
    if (!settled) return;
    if (changedItem) onChanged(changedItem);
    void client.invalidateQueries({ queryKey: scopeKeys.scope(projectId) });
  }, [settled, changedItem, client, projectId, onChanged]);

  const checking =
    ask.mutation.isPending || (requestId !== null && (!outcome || outcome.status === "checking"));
  const words = text.trim();
  const send = () => {
    if (words.length < 3 || checking) return;
    ask.mutation.mutate(
      { scopeId: scope.id ?? "", text: words, releaseNo: release ? Number(release) : null },
      {
        onSuccess: (sent) => {
          setRequestId(sent.id);
        },
        onError: (error) => {
          toast.error("Could not send the feature", readableProblem(error));
        },
      },
    );
  };
  const again = () => {
    setRequestId(null);
    setText("");
    setRelease("");
  };

  return (
    <section
      aria-label="Add a feature"
      className="space-y-3 rounded-xl border border-accent/40 bg-card p-4 text-sm"
    >
      <div className="flex items-start justify-between gap-3">
        <div className="space-y-1">
          <h2 className="text-base font-semibold">Add a feature</h2>
          <p className="text-muted-foreground">
            Describe it in your own words. The analyst checks the scope first: if a feature already
            does it, nothing is added twice; if a related feature exists, it gains the new
            behaviour; otherwise it becomes a new feature.
          </p>
        </div>
        <Button size="sm" variant="ghost" aria-label="Close" onClick={onClose}>
          <X aria-hidden="true" className="size-4" />
        </Button>
      </div>

      {requestId === null ? (
        <form
          className="space-y-3"
          onSubmit={(event) => {
            event.preventDefault();
            send();
          }}
        >
          <div className="space-y-1">
            <label htmlFor={textId} className="font-medium">
              What should the product do?
            </label>
            <Textarea
              id={textId}
              value={text}
              rows={3}
              maxLength={MAX_REQUEST_CHARS}
              placeholder="For example: instructors can copy a course with its lessons as a new draft."
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          </div>
          <div className="flex flex-wrap items-end justify-between gap-3">
            <div className="space-y-1">
              <label htmlFor={releaseId} className="font-medium">
                Release
              </label>
              <Select
                id={releaseId}
                value={release}
                className="w-56"
                onChange={(event) => {
                  setRelease(event.target.value);
                }}
              >
                <option value="">Let the platform choose</option>
                {releases.map((r) => (
                  <option key={r} value={String(r)}>
                    {releaseLabel(r)}
                  </option>
                ))}
              </Select>
            </div>
            <Button
              type="submit"
              size="sm"
              className={ACCENT}
              disabled={words.length < 3 || checking}
            >
              {checking ? "Sending…" : "Check and add"}
            </Button>
          </div>
        </form>
      ) : (
        <Outcome
          outcome={outcome}
          text={words}
          moduleNames={moduleNames}
          onShow={onShow}
          onAgain={again}
        />
      )}
    </section>
  );
}

function Outcome({
  outcome,
  text,
  moduleNames,
  onShow,
  onAgain,
}: {
  outcome: FeatureRequest | undefined;
  text: string;
  moduleNames: ReadonlyMap<string, string>;
  onShow: (itemId: string) => void;
  onAgain: () => void;
}) {
  if (!outcome || outcome.status === "checking") {
    return (
      <div role="status" className="space-y-1">
        <StatusBadge tone="busy" label="Checking against the scope" />
        <p className="text-muted-foreground">“{text}”</p>
      </div>
    );
  }
  const another = (
    <Button size="sm" variant="outline" onClick={onAgain}>
      Ask for another feature
    </Button>
  );
  if (outcome.status === "failed") {
    return (
      <div role="status" className="space-y-2">
        <StatusBadge tone="fail" label="Could not check it" />
        <p>{outcome.error ?? "The check stopped before it finished."}</p>
        {another}
      </div>
    );
  }
  const release = outcome.release_no != null ? releaseLabel(outcome.release_no) : null;
  const where = outcome.module_key
    ? (moduleNames.get(outcome.module_key) ?? outcome.module_key)
    : null;
  const show =
    outcome.item_id != null ? (
      <Button
        size="sm"
        className={ACCENT}
        onClick={() => {
          if (outcome.item_id) onShow(outcome.item_id);
        }}
      >
        Show it
      </Button>
    ) : null;
  let badge: { tone: "ok" | "warn"; label: string };
  let body: string;
  switch (outcome.action) {
    case "exists":
      badge = { tone: "ok", label: "Already in the scope" };
      body = outcome.selected_now
        ? `${outcome.title ?? "This feature"} was left out; it is now chosen for ${release ?? "a release"}.`
        : `${outcome.title ?? "A feature"} already does this${release ? `, in ${release}` : ""}.`;
      break;
    case "extended":
      badge = { tone: "ok", label: "Added to an existing feature" };
      body = outcome.extension_of_title
        ? `${outcome.extension_of_title} is already built: the change becomes ${outcome.title ?? "a feature"} in ${release ?? "the next release"}.`
        : `${outcome.title ?? "The feature"} now also does this${release ? ` (${release})` : ""}.`;
      break;
    case "added":
      badge = { tone: "ok", label: "New feature added" };
      body = `${outcome.title ?? "The feature"}${where ? `, in ${where}` : ""}${release ? `, ${release}` : ""}.`;
      break;
    default:
      badge = { tone: "warn", label: "Not added" };
      body = "Nothing in the scope changed.";
  }
  return (
    <div role="status" className="space-y-2">
      <StatusBadge tone={badge.tone} label={badge.label} />
      <p className="font-medium">{body}</p>
      {outcome.added_acceptance && outcome.added_acceptance.length > 0 ? (
        <div>
          <p className="text-xs text-muted-foreground">New acceptance criteria:</p>
          <ul className="list-disc space-y-0.5 pl-5">
            {outcome.added_acceptance.map((criterion) => (
              <li key={criterion}>{criterion}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {outcome.reason ? <p className="text-muted-foreground">{outcome.reason}</p> : null}
      <div className="flex flex-wrap gap-2">
        {show}
        {another}
      </div>
    </div>
  );
}

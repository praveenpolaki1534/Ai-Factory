import { Inbox as InboxIcon } from "lucide-react";

import { WaitingOnBackend } from "@/components/EndpointGate";
import { ProblemAlert, Skeleton } from "@/components/status";
import { Popover } from "@/components/ui/popover";
import { ApprovalCard } from "@/features/inbox/ApprovalCard";
import { QuestionCard } from "@/features/inbox/QuestionCard";
import { useOpenQuestions, usePendingApprovals } from "@/features/inbox/queries";
import { cn } from "@/lib/utils";

interface InboxProps {
  projectId: string;
  myRole: string | null;
}

function useInbox(projectId: string) {
  const approvals = usePendingApprovals(projectId);
  const questions = useOpenQuestions(projectId);
  const approvalItems = approvals.query.data?.items ?? [];
  const questionItems = questions.query.data?.items ?? [];
  return {
    approvals,
    questions,
    approvalItems,
    questionItems,
    count: approvalItems.length + questionItems.length,
  };
}

/** Everything waiting for a person in this project: approvals first, then questions. */
export function InboxList({ projectId, myRole, limit }: InboxProps & { limit?: number }) {
  const { approvals, questions, approvalItems, questionItems } = useInbox(projectId);
  if (approvals.available === "missing" && questions.available === "missing") {
    return (
      <WaitingOnBackend
        compact
        operation="GET /api/v1/projects/{project_id}/approvals"
        feature="Approvals and questions"
        phase="P3"
      />
    );
  }
  if (approvals.query.isPending && questions.query.isPending) return <Skeleton className="h-24" />;
  const error = approvals.query.error ?? questions.query.error;
  const items = [
    ...approvalItems.map((a) => (
      <ApprovalCard key={a.id} projectId={projectId} approval={a} myRole={myRole} />
    )),
    ...questionItems.map((q) => (
      <QuestionCard key={q.id} projectId={projectId} question={q} myRole={myRole} />
    )),
  ];
  return (
    <div className="flex max-h-full min-h-0 flex-col gap-3">
      {error ? (
        <ProblemAlert
          error={error}
          onRetry={() => {
            void approvals.query.refetch();
            void questions.query.refetch();
          }}
        />
      ) : null}
      {items.length === 0 && !error ? (
        <p className="text-sm text-muted-foreground">
          Nothing is waiting for you. Approvals and agent questions show up here.
        </p>
      ) : (
        items.slice(0, limit ?? items.length)
      )}
      {limit !== undefined && items.length > limit ? (
        <p className="text-xs text-muted-foreground">
          {items.length - limit} more in the inbox in the top bar.
        </p>
      ) : null}
    </div>
  );
}

/** Top-bar inbox: a count of pending decisions and the decisions themselves. */
export function InboxButton({ projectId, myRole }: InboxProps) {
  const { count, approvals } = useInbox(projectId);
  if (approvals.available === "missing") return null;
  const label = count > 0 ? `Inbox, ${String(count)} waiting for you` : "Inbox";
  return (
    <Popover
      label="Inbox"
      className="w-[26rem]"
      trigger={(props) => (
        <button
          {...props}
          type="button"
          aria-label={label}
          title={label}
          className={cn(
            "relative rounded-md p-2 hover:bg-muted max-sm:p-3 pointer-coarse:p-3",
            count > 0 ? "text-warning" : "text-muted-foreground hover:text-foreground",
          )}
        >
          <InboxIcon aria-hidden="true" className="size-[18px]" />
          {count > 0 ? (
            <span className="tabular absolute -top-0.5 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-warning-fill px-1 text-[10px] font-semibold text-signal-foreground">
              {count > 9 ? "9+" : count}
            </span>
          ) : null}
        </button>
      )}
    >
      {() => (
        <div className="max-h-[32rem] space-y-3 overflow-y-auto p-3">
          <p className="px-1 text-sm font-medium">Waiting for you</p>
          <InboxList projectId={projectId} myRole={myRole} />
        </div>
      )}
    </Popover>
  );
}

/** The first pending decision, shown where the run is waiting (office overlay, task panel). */
export function InboxInline({ projectId, myRole }: InboxProps) {
  const { count } = useInbox(projectId);
  if (count === 0) return null;
  return (
    <section aria-label="Waiting for your decision" className="flex max-h-full min-h-0 flex-col">
      <InboxList projectId={projectId} myRole={myRole} limit={1} />
    </section>
  );
}

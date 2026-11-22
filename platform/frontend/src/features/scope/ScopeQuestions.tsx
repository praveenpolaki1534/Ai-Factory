import { useId, useState } from "react";

import { canTry } from "@/api/capabilities";
import { ProblemAlert, StatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { readableProblem } from "@/features/scope/queries";
import {
  MAX_ANSWER_CHARS,
  type ScopeQuestion,
  useAnswerScopeQuestion,
  useScopeQuestions,
} from "@/features/scope/questions";
import { ACCENT } from "@/features/scope/styles";

/**
 * The clarifying questions the requirements raise, on the scope page before approval. Each one
 * names its requirement, offers the answers its note suggests and takes a free answer. Nothing
 * here blocks: approving the scope records what is still open as an assumption. The section is
 * absent when the API does not serve questions or there is nothing to ask.
 */
export function ScopeQuestions({ projectId, canWrite }: { projectId: string; canWrite: boolean }) {
  const { available, query } = useScopeQuestions(projectId);
  const answering = useAnswerScopeQuestion(projectId);
  if (!canTry(available) || !query.data) return null;
  const open = query.data.items.filter((q) => q.status === "open");
  const assumed = query.data.items.filter((q) => q.status === "assumed");
  if (open.length === 0 && assumed.length === 0) return null;
  const canAnswer = canWrite && canTry(answering.available);
  const pending = answering.mutation.isPending ? answering.mutation.variables.questionId : null;

  return (
    <section
      aria-label="Questions about the requirements"
      className="space-y-3 rounded-xl border border-border bg-card p-4 text-sm"
    >
      <div className="space-y-1">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-base font-semibold">Questions about the requirements</h2>
          {open.length > 0 ? (
            <StatusBadge tone="warn" label={`${String(open.length)} open`} />
          ) : (
            <StatusBadge tone="idle" label={`${String(assumed.length)} assumed`} />
          )}
        </div>
        <p className="text-muted-foreground">
          The documents leave these points open. An answer is added to the requirement; anything
          left open is recorded as an assumption when the scope is approved, and never holds the
          build.
        </p>
      </div>
      {answering.mutation.isError ? (
        <ProblemAlert error={readableProblem(answering.mutation.error)} />
      ) : null}
      <ul className="space-y-3">
        {[...open, ...assumed].map((question) => (
          <li key={question.id}>
            <QuestionCard
              question={question}
              canAnswer={canAnswer}
              pending={pending === question.id}
              onAnswer={(optionId, text) => {
                answering.mutation.mutate({ questionId: question.id, optionId, text });
              }}
            />
          </li>
        ))}
      </ul>
    </section>
  );
}

function QuestionCard({
  question,
  canAnswer,
  pending,
  onAnswer,
}: {
  question: ScopeQuestion;
  canAnswer: boolean;
  pending: boolean;
  onAnswer: (optionId: string | null, text: string | null) => void;
}) {
  const group = useId();
  const textId = useId();
  const [option, setOption] = useState<string | null>(null);
  const [text, setText] = useState("");
  const words = text.trim();
  // A conflict is decided by choosing a statement; an ambiguity also takes words alone.
  const ready = question.kind === "conflict" ? option !== null : option !== null || words !== "";

  return (
    <form
      className="space-y-2 rounded-lg border border-border p-3"
      onSubmit={(event) => {
        event.preventDefault();
        if (ready) onAnswer(option, words === "" ? null : words);
      }}
    >
      <p className="font-medium">{question.question}</p>
      {question.status === "assumed" && question.answer?.assumption ? (
        <p className="text-muted-foreground">Assumed for now: {question.answer.assumption}</p>
      ) : null}
      {question.options.length > 0 ? (
        <fieldset className="space-y-1" disabled={!canAnswer || pending}>
          <legend className="sr-only">Suggested answers</legend>
          {question.options.map((choice) => (
            <label key={choice.id} className="flex items-start gap-2">
              <input
                type="radio"
                name={group}
                value={choice.id}
                className="mt-1"
                checked={option === choice.id}
                onChange={() => {
                  setOption(choice.id);
                }}
              />
              <span>{choice.label}</span>
            </label>
          ))}
        </fieldset>
      ) : null}
      {canAnswer ? (
        <div className="flex flex-wrap items-end gap-2">
          <div className="min-w-48 flex-1 space-y-1">
            <label htmlFor={textId} className="text-xs text-muted-foreground">
              {question.options.length > 0 ? "Add a note (optional)" : "Your answer"}
            </label>
            <Input
              id={textId}
              value={text}
              maxLength={MAX_ANSWER_CHARS}
              disabled={pending}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          </div>
          <Button type="submit" size="sm" className={ACCENT} disabled={!ready || pending}>
            {pending ? "Saving…" : "Answer"}
          </Button>
        </div>
      ) : null}
    </form>
  );
}

import { Send } from "lucide-react";
import { useId, useState } from "react";

import { toast } from "@/components/toast-store";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/field";
import { canAnswer, type Question, useAnswer } from "@/features/inbox/queries";
import { formatRelative } from "@/lib/format";
import { cn } from "@/lib/utils";

interface Props {
  projectId: string;
  question: Question;
  myRole: string | null;
}

/** A question an agent asked; the task waits until a person answers (04 §9.4). */
export function QuestionCard({ projectId, question, myRole }: Props) {
  const answer = useAnswer(projectId);
  const name = useId();
  const [option, setOption] = useState<string | null>(question.default_option);
  const [text, setText] = useState("");
  const allowed = canAnswer(myRole);
  const hasOptions = question.options.length > 0;
  const ready = hasOptions ? option !== null || text.trim() !== "" : text.trim() !== "";

  return (
    <article
      aria-label={question.question}
      className="space-y-3 rounded-lg border border-accent/40 bg-card p-4 text-sm"
    >
      <header className="space-y-1">
        <p className="text-xs font-medium text-accent">
          Question{question.task_key ? ` from ${question.task_key}` : ""}
        </p>
        <h3 className="font-semibold">{question.question}</h3>
        {question.impact ? <p className="text-muted-foreground">{question.impact}</p> : null}
        <p className="text-xs text-muted-foreground">
          Asked {formatRelative(question.created_at)}. Without an answer it expires{" "}
          {formatRelative(question.expires_at)}
          {question.default_option ? " and the default is used" : ""}.
        </p>
      </header>
      {question.blocking_requirements.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          Blocks {question.blocking_requirements.join(", ")}
        </p>
      ) : null}
      {allowed ? (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            answer.mutation.mutate(
              { question, optionId: option, text: text.trim() ? text.trim() : null },
              {
                onSuccess: () => {
                  toast.ok("Answer sent", "The task continues with your answer.");
                },
                onError: (error) => {
                  toast.error("Could not send the answer", error);
                },
              },
            );
          }}
        >
          {hasOptions ? (
            <fieldset className="space-y-1">
              <legend className="sr-only">Options</legend>
              {question.options.map((o) => (
                <label
                  key={o.id}
                  className={cn(
                    "flex cursor-pointer items-center gap-2 rounded-md border px-3 py-2",
                    option === o.id ? "border-accent bg-accent-soft/60" : "border-border",
                  )}
                >
                  <input
                    type="radio"
                    name={name}
                    className="accent-[#2563EB]"
                    checked={option === o.id}
                    onChange={() => {
                      setOption(o.id);
                    }}
                  />
                  <span className="flex-1">{o.label}</span>
                  {o.id === question.default_option ? (
                    <span className="text-xs text-muted-foreground">Default</span>
                  ) : null}
                </label>
              ))}
            </fieldset>
          ) : null}
          <label className="block space-y-1">
            <span className="font-medium">
              {hasOptions ? "Add details (optional)" : "Your answer"}
            </span>
            <Textarea
              className="min-h-14"
              maxLength={4000}
              value={text}
              onChange={(e) => {
                setText(e.target.value);
              }}
            />
          </label>
          <Button
            type="submit"
            size="sm"
            disabled={!ready || answer.mutation.isPending || answer.available === "missing"}
          >
            <Send aria-hidden="true" className="size-4" /> Send answer
          </Button>
        </form>
      ) : (
        <p className="text-muted-foreground">Project editors and maintainers can answer.</p>
      )}
    </article>
  );
}

"use client";

import { ArrowExpand01Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { canWait, mainButton } from "@/features/tasks/model/askButtons";
import type { AskingTask } from "@/features/tasks/model/askModel";

/** An ask opened in the list: why, what goes out, what happens then, and the ways to answer. */
export function AskCard({
  task,
  onOpenPage,
}: {
  task: AskingTask;
  onOpenPage: () => void;
}) {
  const { ask } = task;
  const [words, setWords] = useState<string>();
  const answer = useAskAnswer(task);
  const main = mainButton(task, answer, words);

  return (
    <div
      className={surfaceVariants({ className: "space-y-2 text-sm leading-6" })}
    >
      {ask.because && (
        <p dir="auto" className="text-ink-body">
          <CheckedText text={ask.because} facts={ask.facts} />
        </p>
      )}
      <AskContent
        task={task}
        answer={answer}
        words={words}
        onWords={setWords}
      />
      {ask.problem && (
        <p role="alert" className="text-warning">
          {ask.problem}
        </p>
      )}
      {ask.after && <p className="text-ink-faint">{ask.after}</p>}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        {main && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="primary"
            isPending={answer.isBusy}
            onPress={main.onPress}
          >
            {main.label}
          </GaiaButton>
        )}
        {ask.kind === "approval" && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="default-solid"
            isDisabled={answer.isBusy}
            onPress={() => void answer.decide("deny")}
          >
            No
          </GaiaButton>
        )}
        {ask.draft && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="default-solid"
            onPress={() =>
              setWords(words === undefined ? ask.draft?.body : undefined)
            }
          >
            {words === undefined ? "Edit" : "Keep GAIA's words"}
          </GaiaButton>
        )}
        {canWait(task) && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="raised-ghost"
            isDisabled={answer.isBusy}
            onPress={() => void answer.tomorrow()}
          >
            Remind me tomorrow
          </GaiaButton>
        )}
        <GaiaButton
          size="sm"
          variant="raised-ghost"
          tone="body"
          onPress={onOpenPage}
          className="ml-auto text-sm"
        >
          <ArrowExpand01Icon className="size-3.5" />
          Full page
        </GaiaButton>
      </div>
    </div>
  );
}

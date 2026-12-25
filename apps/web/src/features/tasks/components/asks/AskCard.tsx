"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { FullPageButton } from "@/features/tasks/components/asks/FullPageButton";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import {
  canWait,
  denyButton,
  isFixedInSettings,
  mainButton,
} from "@/features/tasks/model/askButtons";
import { writtenText } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** A question up to this long is read whole in the list. */
const LISTED_WHOLE_CHARS = 70;

/** An ask opened in the list: why, what goes out, what happens then, and the ways to answer. */
export function AskCard({
  task,
  onOpenPage,
}: {
  task: AskingTask;
  onOpenPage: () => void;
}) {
  const { ask } = task;
  const written = writtenText(task);
  const [words, setWords] = useState<string>();
  const answer = useAskAnswer(task);
  const main = mainButton(task, answer, words, onOpenPage);
  const deny = denyButton(task, answer);

  return (
    <div
      className={surfaceVariants({ className: "space-y-2 text-sm leading-6" })}
    >
      {/* Asked in one long line, which the list cuts short. */}
      {!ask.happened && ask.prompt.length > LISTED_WHOLE_CHARS && (
        <p dir="auto" className="whitespace-pre-line text-ink wrap-anywhere">
          {ask.prompt}
        </p>
      )}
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
        {deny && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="default-solid"
            isDisabled={answer.isBusy}
            onPress={deny.onPress}
          >
            {deny.label}
          </GaiaButton>
        )}
        {written && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="default-solid"
            onPress={() => setWords(words === undefined ? written : undefined)}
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
        {!isFixedInSettings(task) && <FullPageButton onPress={onOpenPage} />}
      </div>
    </div>
  );
}

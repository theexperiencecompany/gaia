"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AskShown } from "@/features/tasks/components/asks/AskShown";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** What you say yes to, pick from, answer or read: the mail, the choices, a line of your own, what GAIA made. */
export function AskContent({
  task,
  answer,
  words,
  onWords,
}: {
  task: AskingTask;
  answer: AskAnswer;
  /** What it says in your own words, once you started changing it. */
  words?: string;
  onWords: (words: string) => void;
}) {
  const { ask } = task;
  if (ask.kind !== "question")
    return (
      <AskShown
        task={task}
        ticks={answer.ticks}
        words={words}
        onWords={onWords}
      />
    );
  return (
    <div className="space-y-3">
      {ask.choices.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {ask.choices.map((choice) => (
            <GaiaButton
              key={choice}
              size="sm"
              variant="default-solid"
              isDisabled={answer.isBusy}
              onPress={() => void answer.reply(choice)}
            >
              {choice}
            </GaiaButton>
          ))}
        </div>
      )}
      <MessageField
        label="Your answer"
        onSend={(text) => void answer.reply(text)}
      />
    </div>
  );
}

"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { ActionDetails } from "@/features/tasks/components/asks/ActionDetails";
import { ActionList } from "@/features/tasks/components/asks/ActionList";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { DraftField } from "@/features/tasks/components/asks/DraftField";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** What you say yes to, pick from, answer or read: the mail, the choices, a line of your own, what GAIA made. */
export function AskContent({
  task: { ask },
  answer,
  words,
  onWords,
}: {
  task: AskingTask;
  answer: AskAnswer;
  /** The mail in your own words, once you started changing it. */
  words?: string;
  onWords: (words: string) => void;
}) {
  if (ask.draft)
    return words === undefined ? (
      <p
        dir="auto"
        className="whitespace-pre-line text-ink [overflow-wrap:anywhere]"
      >
        <CheckedText text={ask.draft.body} facts={ask.facts} />
      </p>
    ) : (
      <DraftField words={words} onChange={onWords} />
    );
  if (ask.result) return <RichContentRenderer content={ask.result} />;
  if (ask.kind === "question")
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
  const [first, ...more] = ask.actions;
  if (!first) return null;
  return more.length > 0 ? (
    <ActionList actions={ask.actions} ticks={answer.ticks} />
  ) : (
    <ActionDetails details={first.details} />
  );
}

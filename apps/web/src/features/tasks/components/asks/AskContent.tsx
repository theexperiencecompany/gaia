"use client";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { DraftField } from "@/features/tasks/components/asks/DraftField";
import { MessageField } from "@/features/tasks/components/MessageField";
import type { AskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** What you say yes to, pick from or answer: the mail, the choices, or a line of your own. */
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
  if (ask.details.length === 0) return null;
  return (
    <dl className="grid max-h-96 grid-cols-[auto_1fr] gap-x-4 gap-y-1 overflow-y-auto">
      {ask.details.map((detail) => (
        <div key={detail.label} className="contents">
          <dt className="text-ink-muted">{detail.label}</dt>
          <dd
            dir="auto"
            className="whitespace-pre-line text-ink [overflow-wrap:anywhere]"
          >
            {detail.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

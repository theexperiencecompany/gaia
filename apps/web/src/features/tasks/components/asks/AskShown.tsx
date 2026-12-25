"use client";

import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import { ActionDetails } from "@/features/tasks/components/asks/ActionDetails";
import { ActionList } from "@/features/tasks/components/asks/ActionList";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { DraftField } from "@/features/tasks/components/asks/DraftField";
import { ReplyPeople } from "@/features/tasks/components/asks/ReplyPeople";
import type { Ticks } from "@/features/tasks/hooks/useTicks";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** What a yes is for, or what there is to read: the mail, what GAIA would do, what it made. */
export function AskShown({
  task: { ask },
  ticks,
  words,
  onWords,
}: {
  task: AskingTask;
  ticks: Ticks;
  /** What it says in your own words, once you started changing it. */
  words?: string;
  onWords: (words: string) => void;
}) {
  if (ask.draft)
    return (
      <>
        {words === undefined ? (
          <p
            dir="auto"
            className="whitespace-pre-line text-ink [overflow-wrap:anywhere]"
          >
            <CheckedText text={ask.draft.body} facts={ask.facts} />
          </p>
        ) : (
          <DraftField words={words} onChange={onWords} />
        )}
        {ask.draft.replies.length > 0 && (
          <ReplyPeople replies={ask.draft.replies} />
        )}
      </>
    );
  if (ask.result) return <RichContentRenderer content={ask.result} />;
  const [first, ...more] = ask.actions;
  if (!first) return null;
  return more.length > 0 ? (
    <ActionList actions={ask.actions} ticks={ticks} />
  ) : (
    <ActionDetails details={first.details} words={words} onWords={onWords} />
  );
}

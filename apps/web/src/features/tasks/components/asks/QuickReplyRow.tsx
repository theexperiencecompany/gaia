"use client";

import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { OwnText } from "@/features/tasks/components/asks/OwnText";
import { TickRow } from "@/features/tasks/components/asks/TickRow";
import type { QuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** What one of them wrote, and the answer that goes out while it is ticked; open it to change that answer. */
export function QuickReplyRow({
  task,
  answer: { ticks, wordsFor, rewrite },
  isOpen,
  onOpen,
}: {
  task: AskingTask;
  answer: QuickAnswer;
  isOpen: boolean;
  onOpen: () => void;
}) {
  const { id, ask } = task;
  const written = ask.draft?.body ?? "";
  const name = ask.draft?.to_name ?? "";
  const { words, onWords } = wordsFor(task);
  return (
    <TickRow
      label={`Send to ${name}`}
      isTicked={ticks.isTicked(id)}
      onTick={() => ticks.toggle(id)}
      title={name}
      about={ask.mail?.said}
      isChanged={words !== undefined}
      isOpen={isOpen}
      onOpen={onOpen}
      glance={
        <p dir="auto" className="line-clamp-3 text-ink wrap-anywhere">
          <CheckedText text={words ?? written} facts={ask.facts} />
        </p>
      }
    >
      <OwnText
        written={written}
        words={words}
        onWords={onWords}
        onRewrite={(now, change) => rewrite(task, now, change)}
        facts={ask.facts}
      />
    </TickRow>
  );
}

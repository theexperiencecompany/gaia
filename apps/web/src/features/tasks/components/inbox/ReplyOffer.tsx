"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useReplyHabits } from "@/features/tasks/hooks/useReplyHabits";
import { habitWords } from "@/features/tasks/model/inboxModel";

/** After a few yeses in a row to one kind of reply, the offer to stop asking; one at a time. */
export function ReplyOffer() {
  const { habits, decide } = useReplyHabits();
  const offered = habits.find((habit) => habit.is_offered);
  const words = offered && habitWords(offered.kind);
  if (!offered || !words) return null;
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className:
          "flex flex-wrap items-center gap-x-4 gap-y-3 text-sm leading-5",
      })}
    >
      <p className="min-w-60 flex-1 text-ink-body">
        You sent my last {offered.streak} {words.title.toLowerCase()} as I wrote
        them. Send these without asking?
      </p>
      <span className="flex gap-2">
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void decide(offered.kind, true)}
        >
          Yes, send them
        </GaiaButton>
        <GaiaButton
          size="sm"
          variant="raised-ghost"
          onPress={() => void decide(offered.kind, false)}
        >
          Keep asking
        </GaiaButton>
      </span>
    </div>
  );
}

"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { FullPageButton } from "@/features/tasks/components/asks/FullPageButton";
import { QuickReplyList } from "@/features/tasks/components/asks/QuickReplyList";
import { useQuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import { quickButton } from "@/features/tasks/model/askButtons";
import type { QuickReplies } from "@/features/tasks/model/askModel.types";

/** The short replies opened in the list, all read and sent at once. */
export function QuickRepliesCard({
  item: { replies },
  onOpenPage,
}: {
  item: QuickReplies;
  onOpenPage: () => void;
}) {
  const answer = useQuickAnswer(replies);
  const main = quickButton(answer, replies.length);
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "@container space-y-4 text-sm leading-6",
      })}
    >
      <QuickReplyList replies={replies} answer={answer} />
      <div className="flex flex-wrap items-center gap-2">
        <GaiaButton
          size="sm"
          variant="primary"
          isPending={answer.isBusy}
          isDisabled={main.isDisabled}
          onPress={main.onPress}
          className="text-sm"
        >
          {main.label}
        </GaiaButton>
        <GaiaButton
          size="sm"
          variant="raised-ghost"
          isDisabled={answer.isBusy || answer.ticks.ticked.length === 0}
          onPress={() => void answer.tomorrow()}
          className="text-sm"
        >
          Remind me tomorrow
        </GaiaButton>
        <FullPageButton onPress={onOpenPage} />
      </div>
    </div>
  );
}

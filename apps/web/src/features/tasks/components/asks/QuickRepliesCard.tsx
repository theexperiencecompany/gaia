"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { AskButtons } from "@/features/tasks/components/asks/AskButtons";
import { FullPageButton } from "@/features/tasks/components/asks/FullPageButton";
import { QuickReplyList } from "@/features/tasks/components/asks/QuickReplyList";
import { useQuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import type { QuickReplies } from "@/features/tasks/model/askModel.types";
import { asOneAsk } from "@/features/tasks/model/quickReplies";

/** The short replies opened in the list, all read and sent at once. */
export function QuickRepliesCard({
  item: { replies },
  onOpenPage,
}: {
  item: QuickReplies;
  onOpenPage: () => void;
}) {
  const answer = useQuickAnswer(replies);
  const ask = asOneAsk(answer, replies.length);
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "@container space-y-4 text-sm leading-6",
      })}
    >
      <QuickReplyList replies={replies} answer={answer} />
      <AskButtons ask={ask}>
        <FullPageButton onPress={onOpenPage} />
      </AskButtons>
    </div>
  );
}

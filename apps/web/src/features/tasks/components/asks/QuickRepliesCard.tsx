"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { FullPageButton } from "@/features/tasks/components/asks/FullPageButton";
import { QuickReplyList } from "@/features/tasks/components/asks/QuickReplyList";
import { useQuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import { sendLabel } from "@/features/tasks/model/askModel";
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
  return (
    <div className={surfaceVariants({ className: "text-sm leading-6" })}>
      <div className="-mt-2 max-h-96 overflow-y-auto">
        <QuickReplyList replies={replies} answer={answer} />
      </div>
      <div className="flex flex-wrap items-center gap-2 pt-2">
        <GaiaButton
          size="sm"
          variant="primary"
          isPending={answer.isBusy}
          isDisabled={answer.ticked.length === 0}
          onPress={() => void answer.send()}
          className="text-sm"
        >
          {sendLabel(answer.ticked.length, replies.length)}
        </GaiaButton>
        <GaiaButton
          size="sm"
          variant="raised-ghost"
          isDisabled={answer.isBusy || answer.ticked.length === 0}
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

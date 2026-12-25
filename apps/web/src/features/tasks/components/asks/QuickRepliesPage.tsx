"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { AskDock } from "@/features/tasks/components/asks/AskDock";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { QuickReplyList } from "@/features/tasks/components/asks/QuickReplyList";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { useQuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import {
  QUICK_REPLIES_QUESTION,
  quickRepliesLine,
  sendLabel,
} from "@/features/tasks/model/askModel";
import type { QuickReplies } from "@/features/tasks/model/askModel.types";

/** The short replies on a page of their own, among the other asks. */
export function QuickRepliesPage({
  item,
  place,
  onClose,
}: {
  item: QuickReplies;
  place: AskPlace;
  onClose: () => void;
}) {
  const { replies } = item;
  const answer = useQuickAnswer(
    replies,
    place.onNext ?? place.onBack ?? onClose,
  );
  const ticked = answer.ticked.length;
  const main =
    ticked > 0
      ? {
          label: sendLabel(ticked, replies.length),
          onPress: () => void answer.send(),
        }
      : undefined;
  useAskKeys({
    onYes: main?.onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });

  return (
    <AskFrame
      place={place}
      happened={quickRepliesLine(item)}
      question={QUICK_REPLIES_QUESTION}
      onClose={onClose}
      dock={
        <AskDock
          main={main}
          isBusy={answer.isBusy}
          isEditing={false}
          onTomorrow={ticked > 0 ? () => void answer.tomorrow() : undefined}
          onBack={place.onBack}
          onNext={place.onNext}
        />
      }
    >
      <GaiaSays line="I only answered what I already know. Untick any you want to write yourself.">
        <div
          className={surfaceVariants({
            pad: "none",
            className: "px-4 py-1.5 text-base leading-6",
          })}
        >
          <QuickReplyList replies={replies} answer={answer} />
        </div>
      </GaiaSays>
    </AskFrame>
  );
}

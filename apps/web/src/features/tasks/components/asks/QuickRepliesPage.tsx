"use client";

import { AskDock } from "@/features/tasks/components/asks/AskDock";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { QuickReplyList } from "@/features/tasks/components/asks/QuickReplyList";
import { Story } from "@/features/tasks/components/asks/Story";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { useQuickAnswer } from "@/features/tasks/hooks/useQuickAnswer";
import { quickButton } from "@/features/tasks/model/askButtons";
import { wordsOf } from "@/features/tasks/model/askModel";
import type { QuickReplies } from "@/features/tasks/model/askModel.types";

const LINE =
  "I only answered what I already know. Open one to change it, or untick it to write it yourself.";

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
  const main = quickButton(answer, replies.length);
  useAskKeys({
    onYes: main.isDisabled ? undefined : main.onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });

  return (
    <AskFrame
      place={place}
      // Everyone it names is on the page below.
      heading={<AskHeading words={{ ...wordsOf(item), happened: undefined }} />}
      onClose={onClose}
      dock={
        <AskDock
          main={main}
          isBusy={answer.isBusy}
          onTomorrow={
            answer.ticks.ticked.length > 0
              ? () => void answer.tomorrow()
              : undefined
          }
          onBack={place.onBack}
          onNext={place.onNext}
        />
      }
    >
      <Story>
        <GaiaSays part={{ line: LINE, did: "" }}>
          <QuickReplyList replies={replies} answer={answer} />
        </GaiaSays>
      </Story>
    </AskFrame>
  );
}

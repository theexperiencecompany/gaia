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
import type { SteadyHand } from "@/features/tasks/hooks/useSteadyHand";
import { wordsOf } from "@/features/tasks/model/askModel";
import type { QuickReplies } from "@/features/tasks/model/askModel.types";
import { asOneAsk } from "@/features/tasks/model/quickReplies";

const LINE =
  "I only answered what I already know. Open one to change it, or untick it to write it yourself.";

/** The short replies on a page of their own, among the other asks. */
export function QuickRepliesPage({
  item,
  place,
  hand,
  onClose,
}: {
  item: QuickReplies;
  place: AskPlace;
  hand: SteadyHand;
  onClose: () => void;
}) {
  const { replies } = item;
  const answer = useQuickAnswer(replies, () => {
    hand.nextCame();
    (place.onNext ?? place.onBack ?? onClose)();
  });
  const { main, ...rest } = asOneAsk(answer, replies);
  const onPress = () => {
    if (!hand.isTooSoon()) main.onPress();
  };
  const ask = { ...rest, main: { ...main, onPress } };
  useAskKeys({
    onYes: main.isDisabled ? undefined : onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });

  return (
    <AskFrame
      place={place}
      // Everyone it names is on the page below.
      heading={<AskHeading words={{ ...wordsOf(item), happened: undefined }} />}
      onClose={onClose}
      dock={<AskDock ask={ask} onBack={place.onBack} onNext={place.onNext} />}
    >
      <Story>
        <GaiaSays part={{ line: LINE, did: "" }}>
          <QuickReplyList replies={replies} answer={answer} />
        </GaiaSays>
      </Story>
    </AskFrame>
  );
}

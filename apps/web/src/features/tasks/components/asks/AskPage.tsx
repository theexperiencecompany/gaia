"use client";

import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskDock } from "@/features/tasks/components/asks/AskDock";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { Story } from "@/features/tasks/components/asks/Story";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import {
  canWait,
  denyButton,
  mainButton,
} from "@/features/tasks/model/askButtons";
import { keyOf } from "@/features/tasks/model/askEdits";
import { dueWords, wordsOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { storyOf } from "@/features/tasks/model/askStory";

/** One ask on a page of its own: what led to it, what GAIA prepared, what a yes sets off, and the answers. */
export function AskPage({
  task,
  place,
  onClose,
  onDetails,
}: {
  task: AskingTask;
  place: AskPlace;
  onClose: () => void;
  onDetails: () => void;
}) {
  const { ask } = task;
  const kept = useKeptEdits(keyOf(task));
  const answer = useAskAnswer(
    task,
    kept,
    place.onNext ?? place.onBack ?? onClose,
  );
  const edits = useAskEdits(kept, answer.rewrite);
  const main = mainButton(task, answer, edits.made, onDetails);
  const { before, now } = storyOf(task);
  useAskKeys({
    onYes: main?.isDisabled ? undefined : main?.onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });

  return (
    <AskFrame
      place={place}
      heading={<AskHeading words={wordsOf(task)} facts={ask.facts} />}
      due={dueWords(task)}
      onClose={onClose}
      onDetails={onDetails}
      dock={
        <AskDock
          main={main}
          isBusy={answer.isBusy}
          deny={denyButton(task, answer)}
          onTomorrow={canWait(task) ? () => void answer.tomorrow() : undefined}
          onBack={place.onBack}
          onNext={place.onNext}
        />
      }
    >
      <Story steps={before}>
        <GaiaSays part={now} facts={ask.facts} after={ask.after}>
          <AskContent
            task={task}
            ticks={answer.ticks}
            found={now.found}
            onReply={answer.reply}
            onAskGaia={answer.talk}
            onChange={answer.allowWithChange}
            {...edits.fields}
          />
        </GaiaSays>
      </Story>
    </AskFrame>
  );
}

"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskDock } from "@/features/tasks/components/asks/AskDock";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { CameIn } from "@/features/tasks/components/asks/CameIn";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { canWait, mainButton } from "@/features/tasks/model/askButtons";
import { dueWords } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** One ask on a page of its own, to go through them all without going back to the list. */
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
  const [words, setWords] = useState<string>();
  const answer = useAskAnswer(task, place.onNext ?? place.onBack ?? onClose);
  const main = mainButton(task, answer, words);
  useAskKeys({
    onYes: main?.onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });
  const startOrStopEditing = () =>
    setWords(words === undefined ? ask.draft?.body : undefined);

  return (
    <AskFrame
      place={place}
      happened={
        ask.happened && <CheckedText text={ask.happened} facts={ask.facts} />
      }
      question={ask.prompt}
      due={dueWords(task)}
      onClose={onClose}
      onDetails={onDetails}
      dock={
        <AskDock
          main={main}
          isBusy={answer.isBusy}
          onDeny={
            ask.kind === "approval"
              ? () => void answer.decide("deny")
              : undefined
          }
          onEdit={ask.draft ? startOrStopEditing : undefined}
          isEditing={words !== undefined}
          onTomorrow={canWait(task) ? () => void answer.tomorrow() : undefined}
          onBack={place.onBack}
          onNext={place.onNext}
        />
      }
    >
      {ask.mail && <CameIn mail={ask.mail} app="gmail" />}
      <GaiaSays
        line={
          ask.because && <CheckedText text={ask.because} facts={ask.facts} />
        }
      >
        <div
          className={surfaceVariants({
            className: "text-base leading-6 empty:hidden",
          })}
        >
          <AskContent
            task={task}
            answer={answer}
            words={words}
            onWords={setWords}
          />
        </div>
        {ask.problem && (
          <p role="alert" className="text-sm leading-5 text-warning">
            {ask.problem}
          </p>
        )}
        {ask.after && (
          <p className="text-sm leading-5 text-ink-faint">{ask.after}</p>
        )}
      </GaiaSays>
    </AskFrame>
  );
}

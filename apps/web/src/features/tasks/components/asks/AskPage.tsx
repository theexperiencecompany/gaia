"use client";

import { useState } from "react";

import { Unfold } from "@/components/shared/Unfold";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskDock } from "@/features/tasks/components/asks/AskDock";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { Story } from "@/features/tasks/components/asks/Story";
import { TaskSettings } from "@/features/tasks/components/page/TaskSettings";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import { useTaskPage } from "@/features/tasks/hooks/useTaskPage";
import {
  canWait,
  denyButton,
  isAboutStart,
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
  onOpen,
  onClose,
}: {
  task: AskingTask;
  place: AskPlace;
  onOpen: (task: { id: string }) => void;
  onClose: () => void;
}) {
  const { ask } = task;
  const page = useTaskPage(task, onClose);
  const [isSettings, setIsSettings] = useState(false);
  const [isWhenOpen, setIsWhenOpen] = useState(false);
  /** What is put right in its settings is put right here, without leaving the page. */
  const onFix = () => {
    setIsSettings(true);
    setIsWhenOpen(isAboutStart(task));
  };
  const kept = useKeptEdits(keyOf(task));
  const answer = useAskAnswer(
    task,
    kept,
    place.onNext ?? place.onBack ?? onClose,
  );
  const edits = useAskEdits(kept, answer.rewrite);
  const main = mainButton(task, answer, edits.made, onFix);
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
      settings={
        <Unfold isOpen={isSettings}>
          {/* The rows reach past the words they line up with, so they light up whole. */}
          <div className="px-2 pt-3">
            <TaskSettings
              page={page}
              isWhenOpen={isWhenOpen}
              onWhenOpen={setIsWhenOpen}
              onOpen={onOpen}
            />
          </div>
        </Unfold>
      }
      onClose={onClose}
      onDetails={() => setIsSettings(!isSettings)}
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

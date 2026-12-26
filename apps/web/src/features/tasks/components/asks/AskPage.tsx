"use client";

import { useState } from "react";

import { Unfold } from "@/components/shared/Unfold";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskDock } from "@/features/tasks/components/asks/AskDock";
import {
  EndedChip,
  EndedDock,
} from "@/features/tasks/components/asks/AskEnded";
import {
  AskFrame,
  type AskPlace,
} from "@/features/tasks/components/asks/AskFrame";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { MailCounts } from "@/features/tasks/components/asks/MailCounts";
import { Story } from "@/features/tasks/components/asks/Story";
import { StoryStep } from "@/features/tasks/components/asks/StoryStep";
import { TaskSettings } from "@/features/tasks/components/page/TaskSettings";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useAskEnding } from "@/features/tasks/hooks/useAskEnding";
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
import { pastPart, storyOf } from "@/features/tasks/model/askStory";

/** What an ask is titled with on its page, where chips under it count the mails its first sentence is about. */
const headingWords = (task: AskingTask) =>
  task.ask.mails.length > 0
    ? { ...wordsOf(task), happened: undefined }
    : wordsOf(task);

/** One ask on a page of its own: what led to it, what GAIA prepared, what a yes sets off, and the answers. */
export function AskPage({
  task,
  endedAt,
  place,
  onOpen,
  onClose,
}: {
  /** As it asks, or as it last did. */
  task: AskingTask;
  /** When it was seen to wait no more (epoch ms); then the page shows how it ended, and stays. */
  endedAt?: number;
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
  const ended = useAskEnding(task, endedAt);
  // An answer given on this very page moves on by itself.
  const ending = answer.isBusy || edits.made.isChanging ? undefined : ended;
  const main = ending ? undefined : mainButton(task, answer, edits.made, onFix);
  const { before, now } = storyOf(task);
  useAskKeys({
    onYes: main?.isDisabled ? undefined : main?.onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });

  return (
    <AskFrame
      place={place}
      heading={<AskHeading words={headingWords(task)} facts={ask.facts} />}
      due={ending ? undefined : dueWords(task)}
      counts={
        (ending || ask.mails.length > 0) && (
          <>
            {ending && <EndedChip ending={ending} />}
            {ask.mails.length > 0 && <MailCounts mails={ask.mails} />}
          </>
        )
      }
      settings={
        <Unfold isOpen={isSettings}>
          <div className="pt-3">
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
        ending ? (
          <EndedDock
            onBack={place.onBack}
            onNext={place.onNext}
            onClose={onClose}
          />
        ) : (
          <AskDock
            main={main}
            isBusy={answer.isBusy}
            deny={denyButton(task, answer)}
            onTomorrow={
              canWait(task) ? () => void answer.tomorrow() : undefined
            }
            onBack={place.onBack}
            onNext={place.onNext}
          />
        )
      }
    >
      <Story steps={before}>
        <GaiaSays
          part={ending ? pastPart(now, task) : now}
          facts={ask.facts}
          after={ending ? undefined : ask.after}
          isLast={ending ? !ending.step : undefined}
        >
          {ending ? (
            <AskContent
              task={task}
              ticks={ending.ticks}
              found={now.found}
              picked={ending.picked}
              onAskGaia={answer.talk}
            />
          ) : (
            <AskContent
              task={task}
              ticks={answer.ticks}
              found={now.found}
              onReply={answer.reply}
              onAskGaia={answer.talk}
              onInstead={answer.instead}
              onElsewhere={answer.watchElsewhere}
              onResend={answer.resend}
              {...edits.fields}
            />
          )}
        </GaiaSays>
        {ending?.step && (
          <StoryStep
            step={ending.step}
            isFirst={false}
            isLast
            isCompact={false}
          />
        )}
      </Story>
    </AskFrame>
  );
}

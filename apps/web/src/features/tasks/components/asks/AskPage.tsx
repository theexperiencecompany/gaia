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
import { ResultTalk } from "@/features/tasks/components/asks/ResultTalk";
import { Story } from "@/features/tasks/components/asks/Story";
import { StoryStep } from "@/features/tasks/components/asks/StoryStep";
import { TaskSettings } from "@/features/tasks/components/page/TaskSettings";
import { useAsk } from "@/features/tasks/hooks/useAsk";
import { useAskEnding } from "@/features/tasks/hooks/useAskEnding";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { useTaskPage } from "@/features/tasks/hooks/useTaskPage";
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
  const answering = useAsk(task, {
    onAnswered: place.onNext ?? place.onBack ?? onClose,
    // What is put right in its settings is put right here, without leaving the page.
    onSettings: (part) => {
      setIsSettings(true);
      setIsWhenOpen(part === "start");
    },
  });
  const ended = useAskEnding(task, endedAt);
  // An answer given on this very page moves on by itself.
  const isMine = answering.isBusy || answering.isChanging;
  const ending = isMine ? undefined : ended;
  const main = ending ? undefined : answering.main;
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
            ask={answering}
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
          isFollowed={
            ask.talk?.length > 0 ||
            answering.asking !== undefined ||
            ending?.step !== undefined
          }
        >
          <AskContent
            task={task}
            found={now.found}
            {...(ending ? ending.fields : answering.fields)}
          />
        </GaiaSays>
        {ask.result && (
          <ResultTalk
            talk={ask.talk}
            asking={answering.asking}
            field={ask.ways.field}
            onAsk={ending ? undefined : answering.fields.onSay}
          />
        )}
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

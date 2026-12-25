"use client";

import { Calendar03Icon, MoreHorizontalIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft, ChevronRight } from "@/components/shared/icons";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskDock } from "@/features/tasks/components/asks/AskDock";
import { CameIn } from "@/features/tasks/components/asks/CameIn";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { StepButton } from "@/features/tasks/components/asks/StepButton";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskKeys } from "@/features/tasks/hooks/useAskKeys";
import { canWait, mainButton } from "@/features/tasks/model/askButtons";
import { type AskingTask, dueWords } from "@/features/tasks/model/askModel";
import { cn } from "@/lib/utils";

/** Where this ask stands among all that wait for you. */
export interface AskPlace {
  at: number;
  of: number;
  onBack?: () => void;
  onNext?: () => void;
}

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
  /** Opens the task's own settings. */
  onDetails: () => void;
}) {
  const { ask } = task;
  const [words, setWords] = useState<string>();
  const answer = useAskAnswer(task, place.onNext ?? place.onBack ?? onClose);
  const main = mainButton(task, answer, words);
  const due = dueWords(task);
  useAskKeys({
    onYes: main?.onPress,
    onBack: place.onBack,
    onNext: place.onNext,
  });

  return (
    <main className="@container flex h-full w-full flex-col text-ink">
      <div className="flex h-13 shrink-0 items-center justify-between px-4">
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="body"
          hoverTone="ink"
          onPress={onClose}
        >
          <ChevronLeft className="size-4" />
          Tasks
        </GaiaButton>
        <div className="flex items-center gap-1">
          <span className="px-2 text-sm tabular-nums text-ink-faint">
            {place.at} of {place.of}
          </span>
          {/* A phone has no room for these beside the answers. */}
          <StepButton
            label="Previous"
            size="sm"
            onStep={place.onBack}
            className="@md:hidden"
          >
            <ChevronLeft className="size-4" />
          </StepButton>
          <StepButton
            label="Next"
            size="sm"
            onStep={place.onNext}
            className="@md:hidden"
          >
            <ChevronRight className="size-4" />
          </StepButton>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <article className="mx-auto w-full max-w-3xl space-y-8 px-5 pt-6 pb-10">
          <header className="flex items-start justify-between gap-4">
            <div className="space-y-3">
              <h1
                dir="auto"
                className="text-2xl leading-8 font-medium text-ink-strong [overflow-wrap:anywhere]"
              >
                {ask.happened && (
                  <span className="block text-ink-muted">
                    <CheckedText text={ask.happened} facts={ask.facts} />
                  </span>
                )}
                {ask.prompt}
              </h1>
              {due && (
                <p
                  className={cn(
                    "flex items-center gap-2 text-sm",
                    due.isPressing ? "text-warning" : "text-ink-muted",
                  )}
                >
                  <Calendar03Icon className="size-4" />
                  {due.text}
                </p>
              )}
            </div>
            <GaiaButton
              isIconOnly
              size="sm"
              variant="quiet"
              tone="muted"
              hoverTone="ink"
              aria-label="Task settings"
              onPress={onDetails}
            >
              <MoreHorizontalIcon className="size-4" />
            </GaiaButton>
          </header>

          <div className="space-y-4">
            {ask.mail && <CameIn mail={ask.mail} app="gmail" />}
            <div className="flex gap-4">
              <AppMark id="gaia" size={36} />
              <div className="min-w-0 flex-1 space-y-3">
                <p
                  dir="auto"
                  className="flex min-h-9 flex-wrap items-center gap-x-2 text-base leading-6 text-ink"
                >
                  <span className="font-medium">GAIA</span>
                  {ask.because && (
                    <span>
                      <CheckedText text={ask.because} facts={ask.facts} />
                    </span>
                  )}
                </p>
                <div
                  className={surfaceVariants({
                    className: "text-base leading-6",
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
                  <p className="text-sm leading-5 text-ink-faint">
                    {ask.after}
                  </p>
                )}
              </div>
            </div>
          </div>
        </article>
      </div>

      <div className="shrink-0 px-4 pt-2 pb-6">
        <AskDock
          main={main}
          isBusy={answer.isBusy}
          onDeny={
            ask.kind === "approval"
              ? () => void answer.decide("deny")
              : undefined
          }
          onEdit={
            ask.draft
              ? () =>
                  setWords(words === undefined ? ask.draft?.body : undefined)
              : undefined
          }
          isEditing={words !== undefined}
          onTomorrow={canWait(task) ? () => void answer.tomorrow() : undefined}
          onBack={place.onBack}
          onNext={place.onNext}
        />
      </div>
    </main>
  );
}

"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { AskShown } from "@/features/tasks/components/asks/AskShown";
import { CameIn } from "@/features/tasks/components/asks/CameIn";
import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { DeckChoices } from "@/features/tasks/components/deck/DeckChoices";
import { taskPath } from "@/features/tasks/constants";
import { dueWords, writtenText } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import type { CardEdits } from "@/features/tasks/model/deckModel";
import { cn } from "@/lib/utils";

/** What a card holds: what happened and what is asked, what came in, and what GAIA made of it. */
export function DeckCardBody({
  task,
  edits: { words, picked, ticked },
  onEdits,
  no,
  onNo,
  isRewriting,
}: {
  task: AskingTask;
  edits: CardEdits;
  onEdits: (change: Partial<CardEdits>) => void;
  /** The no to what GAIA wants to do; unset when there is nothing to refuse. */
  no?: string;
  onNo: () => void;
  isRewriting: boolean;
}) {
  const { ask } = task;
  const due = dueWords(task);
  const written = writtenText(task);
  const hasBody = ask.draft || ask.result || ask.actions.length > 0;
  const toggle = (id: string) =>
    onEdits({
      ticked: ask.actions
        .map((action) => action.id)
        .filter((each) => ticked.includes(each) !== (each === id)),
    });

  return (
    <div className="h-full space-y-5 overflow-y-auto overscroll-contain no-scrollbar px-5 pt-5 pb-6">
      <header className="space-y-2">
        <h1
          dir="auto"
          className="text-xl leading-7 font-medium text-balance text-ink-strong wrap-anywhere"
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
              "text-sm",
              due.isPressing ? "text-warning" : "text-ink-muted",
            )}
          >
            {due.text}
          </p>
        )}
      </header>
      {ask.mail && <CameIn mail={ask.mail} app="gmail" />}
      {ask.choices.length > 0 && (
        <DeckChoices
          choices={ask.choices}
          picked={picked}
          onPick={(choice) => onEdits({ picked: choice })}
        />
      )}
      {(hasBody || ask.because) && (
        <GaiaSays
          line={
            ask.because && <CheckedText text={ask.because} facts={ask.facts} />
          }
        >
          {hasBody && (
            <div
              aria-busy={isRewriting}
              className={surfaceVariants({
                className: cn(
                  "text-base leading-6 transition-opacity duration-300",
                  isRewriting && "animate-pulse opacity-60",
                ),
              })}
            >
              <AskShown
                task={task}
                ticks={{
                  ticked,
                  isTicked: (id) => ticked.includes(id),
                  toggle,
                }}
                words={words}
                onWords={(own) => onEdits({ words: own })}
              />
            </div>
          )}
          {ask.problem && (
            <p role="alert" className="text-sm leading-5 text-warning">
              {ask.problem}
            </p>
          )}
          {ask.after && (
            <p className="text-sm leading-5 text-ink-faint">{ask.after}</p>
          )}
        </GaiaSays>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {written && !isRewriting && (
          <GaiaButton
            size="sm"
            shape="pill"
            variant="default-solid"
            onPress={() =>
              onEdits({ words: words === undefined ? written : undefined })
            }
          >
            {words === undefined ? "Edit" : "Keep GAIA's words"}
          </GaiaButton>
        )}
        {no && (
          <GaiaButton
            size="sm"
            shape="pill"
            variant="default-solid"
            onPress={onNo}
          >
            {no}
          </GaiaButton>
        )}
        <LinkButton
          href={taskPath(task.id)}
          size="sm"
          variant="quiet"
          tone="muted"
          hoverTone="ink"
        >
          See everything
        </LinkButton>
      </div>
    </div>
  );
}

"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskDue } from "@/features/tasks/components/asks/AskDue";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { Story } from "@/features/tasks/components/asks/Story";
import { taskPath } from "@/features/tasks/constants";
import type { DeckCardState } from "@/features/tasks/hooks/useDeckCard";
import { dueWords, wordsOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { storyOf } from "@/features/tasks/model/askStory";

/** What a card holds: the ask's own page, a size smaller. */
export function DeckCardBody({
  task,
  card: { fields, ticks },
}: {
  task: AskingTask;
  card: DeckCardState;
}) {
  const { ask } = task;
  const due = dueWords(task);
  const { before, now } = storyOf(task);

  return (
    <div className="@container h-full space-y-5 overflow-y-auto overscroll-contain mask-b-from-90% mask-b-to-96% no-scrollbar px-5 pt-5 pb-20 text-base leading-6">
      <header className="space-y-2">
        <h1
          dir="auto"
          className="text-xl leading-7 font-medium text-pretty text-ink-strong wrap-anywhere"
        >
          <AskHeading words={wordsOf(task)} facts={ask.facts} />
        </h1>
        {due && <AskDue due={due} />}
      </header>
      <Story steps={before} isCompact>
        <GaiaSays part={now} facts={ask.facts} after={ask.after} isCompact>
          <AskContent
            size="phone"
            task={task}
            found={now.found}
            ticks={ticks}
            {...fields}
            // The line under the card changes a single text; only one of several has its own.
            onRewrite={ask.actions.length > 1 ? fields.onRewrite : undefined}
          />
        </GaiaSays>
      </Story>
      <LinkButton
        href={taskPath(task.id)}
        size="sm"
        variant="quiet"
        tone="muted"
        hoverTone="ink"
        className="text-sm"
      >
        Open in GAIA
      </LinkButton>
    </div>
  );
}

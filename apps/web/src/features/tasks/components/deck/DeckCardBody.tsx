"use client";

import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { AskHeading } from "@/features/tasks/components/asks/AskHeading";
import { AskNotices } from "@/features/tasks/components/asks/AskNotices";
import { AskTalk } from "@/features/tasks/components/asks/AskTalk";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { Story } from "@/features/tasks/components/asks/Story";
import {
  AskFacesContext,
  useAskFaces,
} from "@/features/tasks/hooks/useAskFaces";
import type { DeckCardState } from "@/features/tasks/hooks/useDeckCard";
import { noticesOf, titleOf } from "@/features/tasks/model/askModel";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { storyOf } from "@/features/tasks/model/askStory";

/** What a card holds: the ask's own page, a size smaller. */
export function DeckCardBody({
  task,
  card: { fields, asking },
}: {
  task: AskingTask;
  card: DeckCardState;
}) {
  const { ask } = task;
  const { before, now } = storyOf(task);
  const faces = useAskFaces(task);

  return (
    <AskFacesContext value={faces}>
      <div className="@container h-full space-y-5 overflow-y-auto overscroll-contain mask-b-from-90% mask-b-to-96% no-scrollbar px-5 pt-5 pb-20 text-base leading-6">
        <header className="space-y-2">
          <h1
            dir="auto"
            className="text-xl leading-7 font-medium text-pretty text-ink-strong wrap-anywhere"
          >
            <AskHeading words={titleOf(task)} facts={ask.facts} />
          </h1>
          <AskNotices notices={noticesOf(task)} />
        </header>
        <Story steps={before} isCompact>
          <GaiaSays
            part={now}
            facts={ask.facts}
            after={ask.after}
            isCompact
            isFollowed={ask.talk?.length > 0 || asking !== undefined}
          >
            <AskContent
              size="phone"
              task={task}
              found={now.found}
              {...fields}
              // The line under the card changes a single text; only one of several has its own.
              onRewrite={ask.actions.length > 1 ? fields.onRewrite : undefined}
            />
          </GaiaSays>
          <AskTalk talk={ask.talk} asking={asking} isCompact />
        </Story>
      </div>
    </AskFacesContext>
  );
}

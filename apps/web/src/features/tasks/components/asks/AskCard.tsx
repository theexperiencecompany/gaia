"use client";

import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AskContent } from "@/features/tasks/components/asks/AskContent";
import { FullPageButton } from "@/features/tasks/components/asks/FullPageButton";
import { GaiaSays } from "@/features/tasks/components/asks/GaiaSays";
import { Story } from "@/features/tasks/components/asks/Story";
import { useAskAnswer } from "@/features/tasks/hooks/useAskAnswer";
import { useAskEdits } from "@/features/tasks/hooks/useAskEdits";
import { useKeptEdits } from "@/features/tasks/hooks/useKeptEdits";
import {
  canWait,
  denyButton,
  isFixedInSettings,
  mainButton,
} from "@/features/tasks/model/askButtons";
import { keyOf } from "@/features/tasks/model/askEdits";
import type { AskingTask } from "@/features/tasks/model/askModel.types";
import { storyOf } from "@/features/tasks/model/askStory";

/** An ask opened in the list: its page a size smaller, with only what began it, and the ways to answer. */
export function AskCard({
  task,
  onOpenPage,
}: {
  task: AskingTask;
  onOpenPage: () => void;
}) {
  const { ask } = task;
  const kept = useKeptEdits(keyOf(task));
  const answer = useAskAnswer(task, kept);
  const edits = useAskEdits(kept, answer.rewrite);
  const main = mainButton(task, answer, edits.made, onOpenPage);
  const deny = denyButton(task, answer);
  const { before, now } = storyOf(task);

  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className: "@container space-y-4 text-sm leading-6",
      })}
    >
      <Story steps={before.slice(0, 1)} isCompact>
        <GaiaSays part={now} facts={ask.facts} after={ask.after} isCompact>
          <AskContent
            size="card"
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
      <div className="flex flex-wrap items-center gap-2">
        {main && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="primary"
            isPending={answer.isBusy}
            isDisabled={main.isDisabled}
            onPress={main.onPress}
          >
            {main.label}
          </GaiaButton>
        )}
        {deny && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="default-soft"
            isDisabled={answer.isBusy}
            onPress={deny.onPress}
          >
            {deny.label}
          </GaiaButton>
        )}
        {canWait(task) && (
          <GaiaButton
            size="sm"
            className="text-sm"
            variant="raised-ghost"
            isDisabled={answer.isBusy}
            onPress={() => void answer.tomorrow()}
          >
            Remind me tomorrow
          </GaiaButton>
        )}
        {!isFixedInSettings(task) && <FullPageButton onPress={onOpenPage} />}
      </div>
    </div>
  );
}

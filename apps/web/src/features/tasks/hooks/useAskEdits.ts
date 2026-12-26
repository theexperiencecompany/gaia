"use client";

import type { Kept } from "@/features/tasks/hooks/useKeptEdits";
import {
  during,
  filesOf,
  ownWordsOf,
  ticksOf,
} from "@/features/tasks/model/askEdits";
import type {
  AskingTask,
  Rewrite,
} from "@/features/tasks/model/askModel.types";
import type { AskEdits } from "@/features/tasks/model/askWays.types";
import { sameChangeOf } from "@/features/tasks/model/sameChange";

/** What you change on an ask before you answer it: the mail, each action's text, what you tick and pick. */
export function useAskEdits(
  { ask: { actions } }: AskingTask,
  kept: Kept,
  rewrite: Rewrite,
) {
  const { words, picked, filesOut } = kept.edits;
  const own = ownWordsOf(kept);
  const ticks = ticksOf(
    actions.map(({ id }) => id),
    kept,
  );
  const onRewrite: Rewrite = (...change) => during(kept, rewrite(...change));
  const made: AskEdits = {
    words,
    picked,
    own: own.all,
    ticked: ticks.ticked,
    filesOut,
    isChanging: kept.edits.underWay > 0,
  };
  return {
    /** What the buttons need of it. */
    made,
    fields: {
      ticks,
      words,
      onWords: (changed?: string) => kept.change(() => ({ words: changed })),
      own,
      files: filesOf(kept),
      picked,
      onPick: (choice: string) => kept.change(() => ({ picked: choice })),
      onRewrite,
      same: sameChangeOf(kept, onRewrite),
    },
  };
}

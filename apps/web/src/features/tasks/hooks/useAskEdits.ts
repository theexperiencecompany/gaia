"use client";

import type { Kept } from "@/features/tasks/hooks/useKeptEdits";
import { during, filesOf, ownWordsOf } from "@/features/tasks/model/askEdits";
import type { Rewrite } from "@/features/tasks/model/askModel.types";
import { sameChangeOf } from "@/features/tasks/model/sameChange";

/** What you change on an ask before you answer it: the mail, each action's text, what you pick. */
export function useAskEdits(kept: Kept, rewrite: Rewrite) {
  const { words, picked } = kept.edits;
  const own = ownWordsOf(kept);
  const onRewrite: Rewrite = (...change) => during(kept, rewrite(...change));
  return {
    /** What the buttons need of it. */
    made: { words, picked, own: own.all, isChanging: kept.edits.underWay > 0 },
    fields: {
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

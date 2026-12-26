"use client";

import {
  type KeptEdits,
  NO_EDITS,
  useAskEditsStore,
} from "@/features/tasks/stores/askEditsStore";

/** The edits kept for one ask, by what it says: once that changes, they were made to something else. */
export function useKeptEdits(ask: string) {
  const edits = useAskEditsStore(({ byAsk }) => byAsk[ask] ?? NO_EDITS);
  const change = useAskEditsStore((state) => state.change);
  return {
    edits,
    change: (how: (now: KeptEdits) => Partial<KeptEdits>) => change(ask, how),
  };
}

export type Kept = ReturnType<typeof useKeptEdits>;

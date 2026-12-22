import { useEffect, useId, useMemo } from "react";
import type { BrowserTaskSnapshot } from "../conversation/browser-cards.types";
import {
  emittedAtMs,
  selectLaterRun,
  useBrowserCardRegistry,
} from "./browser-card-registry";
import { browserCardPhase, foldBrowserTask } from "./browser-task";

/** Everything the card derives from its snapshots folded once per render. */
export function useBrowserTask(
  snapshots: BrowserTaskSnapshot[],
  emittedAt: string | null | undefined,
) {
  const folded = useMemo(() => foldBrowserTask(snapshots), [snapshots]);
  const { cardId, session, steps, result } = folded;
  const ownPhase = useMemo(() => browserCardPhase(folded), [folded]);

  // A later run that picks up this card's browser speaks for it: this card shows
  // that run's status and stands down, so no stale "waiting on you" remains.
  const instanceKey = useId();
  const publish = useBrowserCardRegistry((state) => state.publish);
  const withdraw = useBrowserCardRegistry((state) => state.withdraw);
  useEffect(() => {
    publish(instanceKey, {
      cardId,
      emittedAt: emittedAtMs(emittedAt),
      sessionIds: folded.sessionIds,
      phase: ownPhase,
    });
  }, [publish, instanceKey, cardId, emittedAt, folded.sessionIds, ownPhase]);
  useEffect(() => () => withdraw(instanceKey), [withdraw, instanceKey]);
  const laterRun = useBrowserCardRegistry((state) =>
    selectLaterRun(state, instanceKey),
  );
  const superseded = laterRun !== null;
  const phase = laterRun?.phase ?? ownPhase;
  const pendingHandoff = superseded ? undefined : folded.pendingHandoff;

  return {
    cardId,
    session,
    steps,
    pendingHandoff,
    result,
    phase,
    superseded,
    laterCardId: laterRun?.cardId,
    // The latest step's goal, surfaced live on the collapsed steps header.
    currentTask:
      phase.working && !superseded ? steps[steps.length - 1]?.goal : undefined,
  };
}

export type BrowserTaskState = ReturnType<typeof useBrowserTask>;

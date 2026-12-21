"use client";

import { useCallback, useState } from "react";
import { type DemoDay, minutesReached } from "../utils/buildDay";

export interface DayPlayback {
  /** Changes on replay; key the chat with it so the reveal starts over. */
  runId: number;
  onRevealed: (count: number) => void;
  replay: () => void;
  /** Index of the moment on screen now, -1 before the first one lands. */
  activeIndex: number;
  minutesSoFar: number;
  finished: boolean;
}

export function useDayPlayback(day: DemoDay): DayPlayback {
  const [runId, setRunId] = useState(0);
  const [revealed, setRevealed] = useState(0);

  const replay = useCallback(() => {
    setRevealed(0);
    setRunId((id) => id + 1);
  }, []);

  return {
    runId,
    onRevealed: setRevealed,
    replay,
    activeIndex: day.moments.findLastIndex((m) => revealed > m.startsAt),
    minutesSoFar: minutesReached(day.moments, revealed),
    finished: revealed >= day.messages.length,
  };
}

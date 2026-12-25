import { useCallback, useEffect, useRef, useState } from "react";
import type { Actor } from "@/features/mascot/lib/actor";
import { introduction, LAST, type Title } from "../words";

const FINISHED: Title = { at: 0, lines: LAST, isSlow: [true, true] };
const BEAMS_MS = 1300;

interface IntroductionOptions {
  /** Whether the words are on screen. */
  isOpen: boolean;
  /** Whether GAIA says who it is first, or is only there. */
  isIntroducing: boolean;
  slowness: number;
  actor: Actor;
}

/**
 * GAIA says who it is, then what you can hand it, holding each one as it does, and comes to
 * rest on the last title. Once only, and `settle` goes there at once.
 */
export function useIntroduction({
  isOpen,
  isIntroducing,
  slowness,
  actor,
}: IntroductionOptions): { title: Title; settle: () => void } {
  const [titles] = useState(() => introduction(new Date()));
  const [shown, setShown] = useState(isIntroducing ? 0 : titles.length);
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);

  const settle = useCallback(() => {
    if (!isOpen || !isIntroducing) return;
    for (const timer of timers.current) clearTimeout(timer);
    timers.current = [];
    setShown((now) => Math.max(now, titles.length - 1));
    actor.settleInto({ state: "idle" });
  }, [isOpen, isIntroducing, titles, actor]);

  useEffect(() => {
    if (!isOpen || !isIntroducing) return;
    timers.current = titles.slice(1).map(({ at, activity }, i) =>
      setTimeout(
        () => {
          setShown(i + 1);
          actor.settleInto(activity ?? { state: "idle" });
          if (!activity) actor.react({ mood: "beam", ms: BEAMS_MS });
        },
        at * 1000 * slowness,
      ),
    );
    return () => {
      for (const timer of timers.current) clearTimeout(timer);
    };
  }, [isOpen, isIntroducing, titles, slowness, actor]);

  return { title: titles[shown] ?? FINISHED, settle };
}

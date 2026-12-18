"use client";

import { Cursor01Icon } from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useRef, useState } from "react";
import type { LiveCursor } from "../hooks/useLiveBrowser";

/** The cursor fades out once GAIA has not pointed anywhere for this long. */
const CURSOR_IDLE_MS = 4000;

/** Moves are drawn as one glide; the next arrives well within it while GAIA is working. */
const GLIDE =
  "transition-[left,top] duration-200 ease-out motion-reduce:transition-none";

/**
 * Where GAIA is pointing and clicking on the live screen: an accent cursor that
 * glides between the points the browser host reports, with a ring that pulses
 * on each click. It sits over the canvas without taking input, and fades out
 * when GAIA stops pointing.
 */
export function AgentCursor({ cursor }: { cursor: LiveCursor | null }) {
  const [idle, setIdle] = useState(false);
  // The click being pulsed: the host's count only grows, and a move repeats it unchanged.
  const [pulsedClick, setPulsedClick] = useState<number | null>(null);
  const seenClicks = useRef(0);
  useEffect(() => {
    if (!cursor) return undefined;
    setIdle(false);
    if (cursor.clicks > seenClicks.current) setPulsedClick(cursor.clicks);
    seenClicks.current = cursor.clicks;
    const timer = setTimeout(() => {
      setIdle(true);
      setPulsedClick(null);
    }, CURSOR_IDLE_MS);
    return () => clearTimeout(timer);
  }, [cursor]);

  return (
    <AnimatePresence>
      {cursor && !idle && (
        <m.div
          key="agent-cursor"
          data-testid="agent-cursor"
          aria-hidden="true"
          className={`pointer-events-none absolute z-10 ${GLIDE}`}
          style={{ left: `${cursor.x * 100}%`, top: `${cursor.y * 100}%` }}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.2, ease: "easeOut" }}
        >
          {pulsedClick !== null && (
            <m.span
              key={pulsedClick}
              data-testid="agent-cursor-click"
              className="absolute -top-3 -left-3 size-6 rounded-full bg-accent/40 ring-2 ring-accent"
              initial={{ scale: 0.4, opacity: 1 }}
              animate={{ scale: 1.6, opacity: 0 }}
              transition={{ duration: 0.45, ease: "easeOut" }}
            />
          )}
          <Cursor01Icon className="relative size-5 text-accent drop-shadow-md" />
        </m.div>
      )}
    </AnimatePresence>
  );
}

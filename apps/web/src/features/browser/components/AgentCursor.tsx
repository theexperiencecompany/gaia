"use client";

import { Cursor01Icon } from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { LiveCursor } from "../hooks/useLiveBrowser";

/** Moves are drawn as one glide; the next arrives well within it while GAIA is working. */
const GLIDE =
  "transition-[left,top] duration-200 ease-out motion-reduce:transition-none";

/**
 * Where GAIA is pointing and clicking on the live screen: an accent cursor that
 * glides between the points the browser host reports, with a ring that pulses
 * on each new press. It sits over the canvas without taking input; the live
 * browser clears the cursor once GAIA stops pointing, which fades it out.
 */
export function AgentCursor({ cursor }: { cursor: LiveCursor | null }) {
  return (
    <AnimatePresence>
      {cursor && (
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
          {cursor.pressed && (
            <m.span
              key={cursor.clicks}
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

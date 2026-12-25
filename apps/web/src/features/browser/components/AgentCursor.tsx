"use client";

import { Cursor01Icon } from "@icons";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { LiveCursor } from "../types";

/** Moves are drawn as one glide; the next arrives well within it while GAIA is working. */
const GLIDE =
  "transition-[left,top] duration-200 ease-out motion-reduce:transition-none";

/**
 * Where GAIA is pointing on the live screen: an accent cursor that glides between
 * the points the browser host reports. It sits over the canvas without taking
 * input; the live browser owns when it ends. Its presses ring through PressRing.
 */
export function AgentCursor({
  cursor,
}: Readonly<{ cursor: LiveCursor | null }>) {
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
          <Cursor01Icon className="relative size-5 text-accent drop-shadow-md" />
        </m.div>
      )}
    </AnimatePresence>
  );
}

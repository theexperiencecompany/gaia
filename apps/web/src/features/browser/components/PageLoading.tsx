"use client";

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";

/** The line that runs along the top of the live page from the press of a link until the next page draws. */
export function PageLoading({ on }: Readonly<{ on: boolean }>) {
  return (
    <AnimatePresence>
      {on && (
        <m.span
          key="loading"
          data-testid="live-loading"
          aria-hidden="true"
          className="pointer-events-none absolute top-0 left-0 z-10 h-0.5 w-full origin-left bg-accent"
          initial={{ scaleX: 0, opacity: 1 }}
          animate={{ scaleX: 0.85 }}
          exit={{ scaleX: 1, opacity: 0, transition: { duration: 0.25 } }}
          transition={{ duration: 5, ease: [0.1, 0.7, 0.2, 1] }}
        />
      )}
    </AnimatePresence>
  );
}

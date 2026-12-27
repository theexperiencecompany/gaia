import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";

const CHANGE = { duration: 0.18, ease: [0.32, 0.72, 0, 1] } as const;

/** What GAIA does now, each new thing in place of the one before it. */
export function WorkingLine({ text }: Readonly<{ text: string }>) {
  return (
    <AnimatePresence mode="popLayout" initial={false}>
      <m.span
        key={text}
        initial={{ opacity: 0, y: 8 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -8 }}
        transition={CHANGE}
        className="text-shimmer block w-fit"
      >
        {text}
      </m.span>
    </AnimatePresence>
  );
}

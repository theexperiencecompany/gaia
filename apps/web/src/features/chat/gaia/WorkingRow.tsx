import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { GaiaSlot } from "./GaiaSlot";

const CHANGE = { duration: 0.15, ease: [0.32, 0.72, 0, 1] } as const;

/** The live step in words, with GAIA itself beside it: what it holds says which app it is in. */
export function WorkingRow({ text }: Readonly<{ text: string }>) {
  return (
    <div
      data-testid="chat-loading-row"
      aria-live="polite"
      className="mt-3 flex items-center gap-3 pt-2 text-sm font-medium"
    >
      <GaiaSlot name="work" />
      <AnimatePresence mode="wait" initial={false}>
        <m.span
          key={text}
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={CHANGE}
          className="text-shimmer w-fit"
        >
          {text}
        </m.span>
      </AnimatePresence>
    </div>
  );
}

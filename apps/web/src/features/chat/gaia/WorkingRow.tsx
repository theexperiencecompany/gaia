import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { GaiaSlot } from "./GaiaSlot";
import { useStatusBubble } from "./growing";

const CHANGE = { duration: 0.18, ease: [0.32, 0.72, 0, 1] } as const;

/** What GAIA does now, said in the bubble that becomes its answer. */
export function WorkingRow({
  text,
  groupedWithPrev = false,
}: Readonly<{ text: string; groupedWithPrev?: boolean }>) {
  const bubble = useStatusBubble();
  return (
    <div
      data-testid="chat-loading-row"
      aria-live="polite"
      className={`${groupedWithPrev ? "mt-1.5" : "mt-2"} flex items-end gap-3 first:mt-0`}
    >
      <GaiaSlot name="work" />
      <div
        ref={bubble}
        className="imessage-bubble imessage-from-them imessage-grouped-last min-w-0"
      >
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
      </div>
    </div>
  );
}

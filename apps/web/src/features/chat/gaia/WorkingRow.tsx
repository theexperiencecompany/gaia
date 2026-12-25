import type { ToolProgress } from "@shared/api/generated";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { GaiaSlot } from "./GaiaSlot";

const CHANGE = { duration: 0.15, ease: [0.32, 0.72, 0, 1] } as const;

interface WorkingRowProps {
  /** What GAIA is doing now, in words. */
  text: string;
  progress?: ToolProgress | undefined;
}

/** The live step, with GAIA itself beside it. */
export function WorkingRow({ text, progress }: Readonly<WorkingRowProps>) {
  const app = progress?.show_category ? progress.integration_name : null;
  return (
    <div
      data-testid="chat-loading-row"
      aria-live="polite"
      className="mt-3 flex items-center gap-3 pt-2 text-sm"
    >
      <GaiaSlot name="work" />
      <div className="min-w-0">
        <AnimatePresence mode="wait" initial={false}>
          <m.p
            key={text}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={CHANGE}
            className="text-shimmer w-fit font-medium"
          >
            {text}
          </m.p>
        </AnimatePresence>
        {app && <p className="text-ink-faint">{app}</p>}
      </div>
    </div>
  );
}

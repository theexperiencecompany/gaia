import { surfaceVariants } from "@shared/cards/surface";
import * as m from "motion/react-m";

import { SAID } from "@/features/tasks/model/guideTasks";

/** What you want done, in one message of yours. */
export function SayIt() {
  return (
    <m.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, ease: "easeOut" }}
      className="space-y-2"
    >
      <p className="px-4 text-sm text-ink-muted">You</p>
      <p
        className={surfaceVariants({
          tone: "raised",
          className: "max-w-xs text-lg leading-7 text-ink",
        })}
      >
        {SAID}
      </p>
    </m.div>
  );
}

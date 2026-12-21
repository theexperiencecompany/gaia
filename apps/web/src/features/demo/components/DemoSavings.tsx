"use client";

import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { formatWeekly, yearlyHours, yearlyWorkWeeks } from "../utils/buildDay";

interface DemoSavingsProps {
  minutesSoFar: number;
  weeklyMinutes: number;
  finished: boolean;
}

/** Time back, counted up as each moment of the day lands. */
export function DemoSavings({
  minutesSoFar,
  weeklyMinutes,
  finished,
}: DemoSavingsProps) {
  return (
    <div className="flex flex-col gap-1 rounded-3xl bg-zinc-800 p-5">
      <span className="text-sm text-zinc-400">GAIA gives you back</span>
      <AnimatePresence mode="popLayout" initial={false}>
        <m.span
          key={minutesSoFar}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.25 }}
          className="text-5xl font-medium tabular-nums text-zinc-50"
        >
          {formatWeekly(minutesSoFar)}
        </m.span>
      </AnimatePresence>
      <span className="text-zinc-300">every week</span>
      <m.p
        initial={false}
        animate={{ opacity: finished ? 1 : 0, y: finished ? 0 : 6 }}
        transition={{ duration: 0.4 }}
        className="mt-3 text-lg text-zinc-100"
      >
        That's {yearlyHours(weeklyMinutes)} hours a year, or{" "}
        {yearlyWorkWeeks(weeklyMinutes)} full work weeks you get back.
      </m.p>
    </div>
  );
}

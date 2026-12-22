"use client";

import { Separator, Tooltip } from "@heroui/react";
import { InformationCircleIcon } from "@icons";
import NumberFlow from "@number-flow/react";
import { weeklyHours, yearlyHours, yearlyWorkWeeks } from "../utils/buildDay";

interface DemoSavingsProps {
  /** The minutes the replay has reached so far; the headline counts up with it. */
  minutesSoFar: number;
  weeklyMinutes: number;
}

/** The headline of the day: hours back each week, then the year it adds up to. */
export function DemoSavings({ minutesSoFar, weeklyMinutes }: DemoSavingsProps) {
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col">
        <div className="flex items-baseline gap-3">
          <NumberFlow
            value={weeklyHours(minutesSoFar)}
            className="text-7xl font-semibold tracking-tight text-zinc-50 tabular-nums"
          />
          <span className="text-2xl font-medium text-zinc-50">hours</span>
        </div>
        <div className="flex items-center gap-1.5 text-lg text-zinc-400">
          back every week
          <Tooltip delay={150}>
            <Tooltip.Trigger aria-label="How this is estimated">
              <InformationCircleIcon className="size-4 text-zinc-500" />
            </Tooltip.Trigger>
            <Tooltip.Content placement="top">
              Estimated from the typical time these tasks take by hand.
            </Tooltip.Content>
          </Tooltip>
        </div>
      </div>
      <div className="flex items-center gap-5">
        <Stat value={yearlyHours(weeklyMinutes)} label="hours a year" />
        <Separator orientation="vertical" className="h-10" />
        <Stat
          value={yearlyWorkWeeks(weeklyMinutes)}
          label="work weeks a year"
        />
      </div>
    </div>
  );
}

function Stat({ value, label }: { value: number; label: string }) {
  return (
    <div className="flex flex-col">
      <span className="text-2xl font-medium text-zinc-100 tabular-nums">
        {value}
      </span>
      <span className="text-sm text-zinc-500">{label}</span>
    </div>
  );
}

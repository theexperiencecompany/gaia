"use client";

import { cn } from "@/lib/utils";
import { clockLabel, formatShort, type PlayedMoment } from "../utils/buildDay";

interface DemoTimelineProps {
  moments: PlayedMoment[];
  activeIndex: number;
}

/** The day's moments in clock order; the one on the phone now is lit. */
export function DemoTimeline({ moments, activeIndex }: DemoTimelineProps) {
  return (
    <ol className="flex flex-col gap-1">
      {moments.map((moment, index) => (
        <li
          key={moment.need}
          className={cn(
            "flex items-center gap-4 rounded-2xl px-4 py-3 transition-colors duration-300",
            index === activeIndex ? "bg-zinc-800" : "bg-transparent",
            index > activeIndex && "opacity-40",
          )}
        >
          <span className="w-20 shrink-0 whitespace-nowrap text-sm tabular-nums text-zinc-500">
            {clockLabel(moment.time)}
          </span>
          <span className="flex-1 text-zinc-100">{moment.title}</span>
          <span className="shrink-0 text-sm tabular-nums text-zinc-400">
            {formatShort(moment.minutesPerWeek)} a week
          </span>
        </li>
      ))}
    </ol>
  );
}

"use client";

import { OPTION_STYLE } from "@/features/onboarding/constants/optionStyle";
import { cn } from "@/lib/utils";
import { clockLabel, formatGain, type PlayedMoment } from "../utils/buildDay";

interface DemoMomentsProps {
  moments: PlayedMoment[];
  activeIndex: number;
}

/** The day's moments in one card, each with the pain's own icon and tint; the one on the phone is lit. */
export function DemoMoments({ moments, activeIndex }: DemoMomentsProps) {
  return (
    <ol className="flex flex-col gap-1 rounded-2xl bg-zinc-900 p-2">
      {moments.map((moment, index) => {
        const { icon: Icon, tint } = OPTION_STYLE[moment.need];
        const reached = index <= activeIndex;
        return (
          <li
            key={moment.need}
            className={cn(
              "flex items-center gap-3 rounded-xl p-2.5 transition-all duration-300",
              index === activeIndex && "bg-zinc-800",
              !reached && "opacity-40",
            )}
          >
            <span
              className={cn(
                "flex size-9 shrink-0 items-center justify-center rounded-xl",
                tint.idle,
              )}
            >
              <Icon className="size-4.5" />
            </span>
            <div className="flex min-w-0 flex-1 flex-col">
              <span className="truncate font-medium text-zinc-100">
                {moment.title}
              </span>
              <span className="text-xs text-zinc-500 tabular-nums">
                {clockLabel(moment.time)}
              </span>
            </div>
            <span className="shrink-0 text-sm font-medium text-emerald-400 tabular-nums">
              {formatGain(moment.minutesPerWeek)}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

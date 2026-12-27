"use client";

import { Skeleton } from "@heroui/react";
import { Calendar03Icon } from "@icons";
import type { AskDay } from "@shared/api/generated";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useAskTimes } from "@/features/tasks/hooks/useAskTimes";
import { cn } from "@/lib/utils";

const SHORT_DAY_CHARS = 3;
const LOADING_SLOTS = 6;
const SLOTS = "grid grid-cols-5 gap-2 @max-lg:grid-cols-3";

/** A day of free times, and the one that is picked. */
function Day({
  day: { slots },
  picked,
  onPick,
}: {
  day: AskDay;
  picked?: string;
  onPick: (words: string) => void;
}) {
  return (
    <div className={SLOTS}>
      {slots.map(({ label, words }) => (
        <GaiaButton
          key={words}
          variant={words === picked ? "primary" : "default-soft"}
          aria-pressed={words === picked}
          inset="none"
          onPress={() => onPick(words)}
          className="h-10 min-w-0 text-sm tabular-nums"
        >
          {label}
        </GaiaButton>
      ))}
    </div>
  );
}

/** The times you are free at, a day at a time, to pick one as the answer. */
export function FreeTimes({
  taskId,
  picked,
  onPick,
  isOffered,
}: {
  taskId: string;
  picked?: string;
  onPick: (words: string) => void;
  /** Other answers stand above it, so it opens on a press. */
  isOffered: boolean;
}) {
  const [isOpen, setIsOpen] = useState(!isOffered);
  const { data, isPending } = useAskTimes(taskId, isOpen);
  const [chosen, setChosen] = useState<string>();
  if (!isOpen)
    return (
      <GaiaButton
        size="sm"
        variant="default-soft"
        onPress={() => setIsOpen(true)}
        className="h-9 text-sm"
      >
        <Calendar03Icon className="size-4" />
        When else am I free?
      </GaiaButton>
    );
  if (isPending)
    return (
      <div role="status" aria-label="Reading your calendar" className={SLOTS}>
        {Array.from({ length: LOADING_SLOTS }, (_, at) => (
          <Skeleton key={`slot-${String(at)}`} className="h-10 rounded-full" />
        ))}
      </div>
    );
  const days = data?.days ?? [];
  const open = days.find(({ day }) => day === chosen) ?? days[0];
  if (!open)
    return (
      <p className="text-sm leading-5 text-ink-muted">
        {data?.is_calendar_read
          ? "Your calendar is full for the next seven days. Type a time instead."
          : "I can't see your calendar right now. Type a time instead."}
      </p>
    );
  return (
    <div className="space-y-3">
      <fieldset
        aria-label="Days you are free"
        className="-mx-4 flex min-w-0 gap-1 overflow-x-auto border-0 px-4 no-scrollbar"
      >
        {days.map(({ weekday, day }) => {
          const isOn = day === open.day;
          return (
            <GaiaButton
              key={day}
              aria-pressed={isOn}
              aria-label={`${weekday}, ${day}`}
              variant={isOn ? "default-soft" : "text"}
              tone={isOn ? "strong" : "muted"}
              hoverTone={isOn ? "none" : "ink"}
              inset="snug"
              onPress={() => setChosen(day)}
              className="h-12 min-w-16 shrink-0 flex-col gap-0 text-sm leading-5"
            >
              <span className={cn("text-sm", isOn && "font-medium")}>
                {weekday.slice(0, SHORT_DAY_CHARS)}
              </span>
              <span className="text-xs text-ink-muted">{day}</span>
            </GaiaButton>
          );
        })}
      </fieldset>
      <Day day={open} picked={picked} onPick={onPick} />
    </div>
  );
}

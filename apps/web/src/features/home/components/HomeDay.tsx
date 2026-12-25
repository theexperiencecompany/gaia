"use client";

import { ScrollShadow } from "@heroui/react";
import { useEffect, useRef } from "react";

import { DayEventCard } from "@/features/home/components/DayEventCard";
import {
  clockOf,
  type DayEvent,
  hourName,
  placeEvents,
} from "@/features/home/model/day";
import { cn } from "@/lib/utils";

const HOURS = Array.from({ length: 25 }, (_, hour) => hour);
const HOUR_PX = 60;
const TOP_PX = 12;
/** An hour this close to now would be written over it. */
const TOO_CLOSE_MINUTES = 15;
const y = (minute: number) => (minute * HOUR_PX) / 60 + TOP_PX;

/** Today by the hour, in a window that opens at now. */
export function HomeDay({
  events,
  minute,
}: {
  events: DayEvent[];
  minute: number;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const opensAt = useRef(minute);
  useEffect(() => {
    scroller.current?.scrollTo({ top: y(opensAt.current) - HOUR_PX * 1.25 });
  }, []);
  const next = events
    .filter((event) => event.from > minute)
    .sort((a, b) => a.from - b.from)[0];
  return (
    <section aria-label="Your day">
      <ScrollShadow
        ref={scroller}
        hideScrollBar
        size={56}
        className="h-64 overflow-y-auto lg:h-100"
      >
        <ol className="relative" style={{ height: y(24 * 60) + TOP_PX * 2 }}>
          {HOURS.map((hour) => (
            <li
              key={hour}
              aria-hidden
              className="absolute inset-x-0 flex h-0 items-center gap-3"
              style={{ top: y(hour * 60) }}
            >
              <span
                className={cn(
                  "w-11 shrink-0 text-right text-xs tabular-nums text-ink-ghost",
                  Math.abs(hour * 60 - minute) < TOO_CLOSE_MINUTES &&
                    "opacity-0",
                )}
              >
                {hourName(hour)}
              </span>
              <span className="h-px flex-1 bg-line" />
            </li>
          ))}
          {placeEvents(events).map((placed) => (
            <DayEventCard
              key={placed.event.id}
              placed={placed}
              top={y(placed.event.from)}
              height={y(placed.event.until) - y(placed.event.from)}
              isPast={placed.event.until < minute}
              startsIn={
                placed.event.id === next?.id ? next.from - minute : undefined
              }
            />
          ))}
          <li
            aria-hidden
            className="pointer-events-none absolute inset-x-0 flex h-0 items-center gap-3"
            style={{ top: y(minute) }}
          >
            <span className="w-11 shrink-0 text-right text-xs font-medium tabular-nums text-accent">
              {clockOf(minute)}
            </span>
            <span className="h-px flex-1 bg-accent" />
          </li>
        </ol>
      </ScrollShadow>
    </section>
  );
}

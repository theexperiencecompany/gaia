import { clockOf, lasting, type PlacedEvent } from "@/features/home/model/day";
import { cn } from "@/lib/utils";

/** Room for one line, however short the event. */
const SHORTEST_PX = 20;
/** Shorter than this has room for its name only. */
const TWO_LINES_PX = 44;
/** Air between events that follow or touch each other. */
const GAP_PX = 3;
const HOURS_REM = "3.5rem";

/** One meeting, as tall as it is long. */
export function DayEventCard({
  placed: { event, column, columns },
  top,
  height,
  isPast,
  startsIn,
}: {
  placed: PlacedEvent;
  top: number;
  height: number;
  isPast: boolean;
  /** Minutes until it starts, for the next one only. */
  startsIn?: number;
}) {
  const tall = Math.max(height - GAP_PX - 1, SHORTEST_PX);
  const isShort = tall < TWO_LINES_PX;
  return (
    <li
      className={cn(
        "absolute flex gap-2 overflow-hidden rounded-lg bg-picked-soft pr-3 pl-4 text-sm leading-4.5",
        isShort ? "items-center" : "pt-2",
        isPast && "opacity-45",
      )}
      style={{
        "--picked": event.color,
        top: top + 2,
        height: tall,
        left: `calc(${HOURS_REM} + (100% - ${HOURS_REM}) * ${column / columns})`,
        width: `calc((100% - ${HOURS_REM}) / ${columns} - ${column + 1 < columns ? GAP_PX : 0}px)`,
      }}
    >
      <span
        aria-hidden
        className="absolute inset-y-1.5 left-1.5 w-0.75 rounded-full bg-picked"
      />
      <span className="min-w-0 flex-1">
        <span
          title={event.title}
          className="block truncate font-medium text-ink"
        >
          {event.title}
        </span>
        {!isShort && (
          <span className="block truncate text-ink-muted">
            {clockOf(event.from)} to {clockOf(event.until)}
            {event.where && `, ${event.where}`}
          </span>
        )}
      </span>
      {startsIn !== undefined && columns === 1 && (
        <span className="shrink-0 text-ink-body">in {lasting(startsIn)}</span>
      )}
    </li>
  );
}

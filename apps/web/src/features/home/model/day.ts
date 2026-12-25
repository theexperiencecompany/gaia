import { differenceInMinutes, parseISO, startOfDay } from "date-fns";

import { getEventColor } from "@/features/calendar/utils/eventColors";
import type { CalendarItem } from "@/types/api/calendarApiTypes";
import type { GoogleCalendarEvent } from "@/types/features/calendarTypes";

/** A meeting on today's column, in minutes since midnight. */
export interface DayEvent {
  id: string;
  title: string;
  from: number;
  until: number;
  where?: string;
  color: string;
}

/** An event in its column among those it overlaps, and how many columns they share. */
export interface PlacedEvent {
  event: DayEvent;
  column: number;
  columns: number;
}

const DAY_MINUTES = 24 * 60;

/** Today's events that have a time; one that runs over midnight ends or starts there. */
export function eventsOf(
  events: GoogleCalendarEvent[],
  calendars: CalendarItem[],
  now: Date,
): DayEvent[] {
  const midnight = startOfDay(now);
  const minute = (iso: string) => differenceInMinutes(parseISO(iso), midnight);
  return events.flatMap((event) => {
    const { dateTime: starts } = event.start;
    const { dateTime: ends } = event.end;
    if (!starts || !ends || event.status === "cancelled") return [];
    const from = Math.max(0, minute(starts));
    const until = Math.min(DAY_MINUTES, minute(ends));
    if (until <= 0 || from >= DAY_MINUTES) return [];
    return {
      id: event.id,
      title: event.summary || "Busy",
      from,
      until,
      where: event.location,
      color: event.backgroundColor ?? getEventColor(event, calendars),
    };
  });
}

/** Events that overlap sit side by side; the rest keep the full width. */
export function placeEvents(events: DayEvent[]): PlacedEvent[] {
  const placed: PlacedEvent[] = [];
  let group: PlacedEvent[] = [];
  let groupEnds = 0;
  const closeGroup = () => {
    const columns = Math.max(0, ...group.map(({ column }) => column + 1));
    placed.push(...group.map((one) => ({ ...one, columns })));
    group = [];
  };
  for (const event of [...events].sort((a, b) => a.from - b.from)) {
    if (event.from >= groupEnds) closeGroup();
    const taken = new Set(
      group
        .filter((one) => one.event.until > event.from)
        .map(({ column }) => column),
    );
    let column = 0;
    while (taken.has(column)) column += 1;
    group.push({ event, column, columns: 1 });
    groupEnds = Math.max(groupEnds, event.until);
  }
  closeGroup();
  return placed;
}

/** "36 min", "2 h", "2 h 36 min". */
export function lasting(minutes: number): string {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

/** "9:05" for 545. */
export function clockOf(minutes: number): string {
  const hour = Math.floor(minutes / 60) % 24;
  return `${hour % 12 || 12}:${String(minutes % 60).padStart(2, "0")}`;
}

export const hourName = (hour: number) =>
  `${hour % 12 || 12} ${hour % 24 < 12 ? "AM" : "PM"}`;

import type { EventDeleteRequest, EventUpdateRequest } from "../api/generated";
import type {
  CalendarDeleteOptions,
  CalendarEditOptions,
  CalendarFetchData,
} from "../chat";

export const DEFAULT_EVENT_COLOR = "#00bbff";

const EDITABLE_FIELDS = [
  "summary",
  "description",
  "start",
  "end",
  "is_all_day",
  "timezone",
] as const;

/** The update to send for a proposed edit: only the fields the agent changed. */
export function editEventPayload(
  event: CalendarEditOptions,
): EventUpdateRequest {
  const changed = EDITABLE_FIELDS.filter((field) => event[field] !== undefined);
  return {
    event_id: event.event_id,
    calendar_id: event.calendar_id,
    original_summary: event.original_summary,
    ...Object.fromEntries(changed.map((field) => [field, event[field]])),
  };
}

export function deleteEventPayload(
  event: CalendarDeleteOptions,
): EventDeleteRequest {
  return {
    event_id: event.event_id,
    calendar_id: event.calendar_id,
    summary: event.summary,
  };
}

/** Whether the edit changes what the card shows, so both versions are worth drawing. */
export function hasEventChanges(event: CalendarEditOptions): boolean {
  return [
    event.summary,
    event.description,
    event.start,
    event.end,
    event.is_all_day,
  ].some((field) => field !== undefined);
}

/** Events under the day each falls on, in the order given. */
export function groupByDay<T>(
  events: readonly T[],
  dayOf: (event: T) => string,
): [string, T[]][] {
  const days = new Map<string, T[]>();
  for (const event of events) {
    const day = dayOf(event);
    days.set(day, [...(days.get(day) ?? []), event]);
  }
  return [...days];
}

const utcDay = (time: string) => new Date(time).toISOString().slice(0, 10);

/** The day an existing event falls on; one with no start counts as today. */
export function startDay(
  start: { dateTime?: string | null; date?: string | null } | null | undefined,
): string {
  return utcDay(start?.dateTime || start?.date || new Date().toISOString());
}

export function groupFetchedByDay(
  events: readonly CalendarFetchData[],
): [string, CalendarFetchData[]][] {
  const startsAt = (event: CalendarFetchData) =>
    new Date(event.start_time).getTime();
  return groupByDay(events, ({ start_time }) =>
    start_time.includes("T") ? utcDay(start_time) : start_time,
  ).map(([day, dayEvents]) => [
    day,
    [...dayEvents].sort((a, b) => startsAt(a) - startsAt(b)),
  ]);
}

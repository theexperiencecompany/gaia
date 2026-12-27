import { differenceInCalendarDays, format } from "date-fns";

export const CLOCK = "h:mm a";

/** A day as it reads in a sentence: "today", "yesterday", "tomorrow", "on Monday", "on Dec 2". */
export function onDay(at: Date): string {
  const away = differenceInCalendarDays(at, new Date());
  if (away === 0) return "today";
  if (away === -1) return "yesterday";
  if (away === 1) return "tomorrow";
  return `on ${format(at, Math.abs(away) < 7 ? "EEEE" : "MMM d")}`;
}

/** "at 10:02 AM" today, else with its day: "tomorrow at 9:00 AM". */
export function atMoment(at: Date): string {
  const clock = `at ${format(at, CLOCK)}`;
  const day = onDay(at);
  return day === "today" ? clock : `${day} ${clock}`;
}

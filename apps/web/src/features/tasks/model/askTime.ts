import { format, isThisWeek, isToday, parseISO } from "date-fns";

/** When something came in or was done: the hour today, the day this week, else the date. */
export const shortTime = (iso: string) => {
  const at = parseISO(iso);
  if (isToday(at)) return format(at, "h:mm a");
  return format(at, isThisWeek(at) ? "EEE" : "MMM d");
};

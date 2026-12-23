import { FIXED_LOCALE, formatRelativeDate } from "../utils/dateUtils";

/** A post's age; past a week its date is read in UTC, so the server and the browser agree. */
export function formatPostTime(timestamp: number): string {
  return formatRelativeDate(new Date(timestamp * 1000), {
    locale: FIXED_LOCALE,
    timeZone: "UTC",
  });
}

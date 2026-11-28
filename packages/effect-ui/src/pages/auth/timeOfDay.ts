/**
 * `apps/web/src/features/landing/utils/timeOfDay.ts`, kept as its own module so
 * the auth pages and the desktop redirect loader share one clock.
 */

export type TimeOfDay = "morning" | "day" | "evening" | "night";

export function getTimeOfDay(timezone?: string): TimeOfDay {
  const hour = timezone
    ? new Date(
        new Date().toLocaleString("en-US", { timeZone: timezone }),
      ).getHours()
    : new Date().getHours();
  if (hour >= 6 && hour < 12) return "morning";
  if (hour >= 12 && hour < 19) return "day";
  if (hour >= 19 && hour < 21) return "evening";
  return "night";
}

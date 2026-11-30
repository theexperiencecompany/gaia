const minutesInDay = 1440;
const minutesInMonth = 43200;
const minutesInAlmostTwoDays = 2520;

const compareAsc = (a: Date, b: Date): number =>
  a.getTime() === b.getTime() ? 0 : a.getTime() > b.getTime() ? 1 : -1;

const calendarMonths = (a: Date, b: Date): number =>
  (a.getFullYear() - b.getFullYear()) * 12 + (a.getMonth() - b.getMonth());

const isLastDayOfMonth = (date: Date): boolean =>
  date.getDate() ===
  new Date(date.getFullYear(), date.getMonth() + 1, 0).getDate();

/** `differenceInMonths` from date-fns v4. */
const differenceInMonths = (laterDate: Date, earlierDate: Date): number => {
  const sign = compareAsc(laterDate, earlierDate);
  const difference = Math.abs(calendarMonths(laterDate, earlierDate));
  if (difference < 1) return 0;

  const working = new Date(laterDate.getTime());
  if (working.getMonth() === 1 && working.getDate() > 27) working.setDate(30);
  working.setMonth(working.getMonth() - sign * difference);

  let isLastMonthNotFull = compareAsc(working, earlierDate) === -sign;
  if (
    isLastDayOfMonth(laterDate) &&
    difference === 1 &&
    compareAsc(laterDate, earlierDate) === 1
  ) {
    isLastMonthNotFull = false;
  }

  const result = sign * (difference - Number(isLastMonthNotFull));
  return result === 0 ? 0 : result;
};

const plural = (count: number, one: string, other: string): string =>
  count === 1 ? one : other.replace("{{count}}", String(count));

/**
 * `formatDistanceToNow(date, { addSuffix: false })` for the en-US locale, which
 * is what `PublicIntegrationCard` renders. The card appends " ago" itself.
 */
export const distanceToNow = (isoDate: string, now = Date.now()): string => {
  const then = new Date(isoDate);
  if (Number.isNaN(then.getTime())) return "";

  const nowDate = new Date(now);
  // `formatDistance` normalises to (the earlier date, the later date) before
  // it measures, whichever order the caller passed.
  const first = compareAsc(then, nowDate) > 0 ? nowDate : then;
  const second = compareAsc(then, nowDate) > 0 ? then : nowDate;

  const seconds = (second.getTime() - first.getTime()) / 1000;
  const offsetInSeconds =
    (first.getTimezoneOffset() * 60_000 - second.getTimezoneOffset() * 60_000) /
    1000;
  const minutes = Math.round((seconds - offsetInSeconds) / 60);

  if (minutes < 2) {
    return minutes === 0
      ? "less than a minute"
      : plural(minutes, "1 minute", "{{count}} minutes");
  }
  if (minutes < 45) return plural(minutes, "1 minute", "{{count}} minutes");
  if (minutes < 90) return "about 1 hour";
  if (minutes < minutesInDay) {
    const hours = Math.round(minutes / 60);
    return `about ${plural(hours, "1 hour", "{{count}} hours")}`;
  }
  if (minutes < minutesInAlmostTwoDays) return "1 day";
  if (minutes < minutesInMonth) {
    const days = Math.round(minutes / minutesInDay);
    return plural(days, "1 day", "{{count}} days");
  }
  if (minutes < minutesInMonth * 2) {
    const months = Math.round(minutes / minutesInMonth);
    return `about ${plural(months, "1 month", "{{count}} months")}`;
  }

  const months = differenceInMonths(second, first);
  if (months < 12) {
    const nearestMonth = Math.round(minutes / minutesInMonth);
    return plural(nearestMonth, "1 month", "{{count}} months");
  }

  const monthsSinceStartOfYear = months % 12;
  const years = Math.trunc(months / 12);
  if (monthsSinceStartOfYear < 3) {
    return `about ${plural(years, "1 year", "{{count}} years")}`;
  }
  if (monthsSinceStartOfYear < 9) {
    return `over ${plural(years, "1 year", "{{count}} years")}`;
  }
  return `almost ${plural(years + 1, "1 year", "{{count}} years")}`;
};

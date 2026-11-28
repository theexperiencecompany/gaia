/**
 * Timestamp formatting for a chat bubble, copied from
 * apps/web/src/utils/date/dateUtils.ts (`parseDate`). The React bubble renders
 * this in its hover footer; the port keeps the same string and the same footer
 * so the transcript's geometry matches.
 */

const nth = (date: number): string => {
  if (date > 3 && date < 21) return "th";
  switch (date % 10) {
    case 1:
      return "st";
    case 2:
      return "nd";
    case 3:
      return "rd";
    default:
      return "th";
  }
};

const locale = (): string =>
  typeof navigator === "undefined" ? "en-US" : navigator.language;

const formatRecentRelative = (
  diffInMs: number,
  formattedTime: string,
): string => {
  const seconds = Math.floor(diffInMs / 1000);
  const minutes = Math.floor(seconds / 60);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);

  let relativeTime = "";

  if (days > 0) {
    const remainingHours = hours % 24;
    relativeTime = days === 1 ? "1 day" : `${days} days`;
    if (remainingHours > 0) {
      relativeTime +=
        remainingHours === 1 ? " 1 hour" : ` ${remainingHours} hours`;
    }
  } else if (hours > 0) {
    const remainingMinutes = minutes % 60;
    relativeTime = hours === 1 ? "1 hour" : `${hours} hours`;
    if (remainingMinutes > 0) {
      relativeTime +=
        remainingMinutes === 1 ? " 1 min" : ` ${remainingMinutes} mins`;
    }
  } else if (minutes > 0) {
    relativeTime = minutes === 1 ? "1 min" : ` ${minutes} mins`;
  } else {
    relativeTime = "just now";
  }

  return relativeTime === "just now"
    ? `${relativeTime} (${formattedTime})`
    : `${relativeTime} ago (${formattedTime})`;
};

const formatOlderDate = (date: Date, formattedTime: string): string => {
  const month = date.toLocaleString(locale(), { month: "short" });
  const year = date.toLocaleString(locale(), { year: "2-digit" });
  const day = date.getDate();

  return `${day}${nth(day)} ${month} '${year} (${formattedTime})`;
};

export const parseDate = (isoDateString: string): string => {
  const date = new Date(isoDateString);
  const now = new Date();
  const diffInMs = now.getTime() - date.getTime();

  const formattedTime = date
    .toLocaleString(locale(), {
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
    })
    .toUpperCase();

  if (diffInMs < 7 * 24 * 60 * 60 * 1000) {
    return formatRecentRelative(diffInMs, formattedTime);
  }

  return formatOlderDate(date, formattedTime);
};

import cronstrue from "cronstrue";

// The server's clock writes a month's last Friday L5, cronstrue 5L.
const LAST_WEEKDAY = /\bL([0-7])$/;

/**
 * A plain-English description of a cron expression ("At 08:00 AM, Monday
 * through Friday"), or undefined when cronstrue cannot read it. Description
 * only: whether a schedule is acceptable is the server's call.
 */
export function describeCron(cron: string): string | undefined {
  const expression = cron.trim().replace(LAST_WEEKDAY, "$1L");
  if (!expression) return undefined;
  try {
    return cronstrue.toString(expression, {
      throwExceptionOnParseError: true,
      verbose: false,
    });
  } catch {
    return undefined;
  }
}

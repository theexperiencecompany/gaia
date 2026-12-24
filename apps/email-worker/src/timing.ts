/** Every wait, apart from the logic so the tests can shorten them. */

/** Before the second try of an email; each later wait doubles. */
export const FIRST_RETRY_MS = 30_000;
export const MAX_RETRY_MS = 3_600_000;
/** Before the second try of a report; each later wait doubles. */
export const REPORT_RETRY_MS = 60_000;

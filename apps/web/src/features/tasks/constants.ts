/** The Tasks page; a task's own address is this and its id. */
export const TASKS_PATH = "/tasks";
export const taskPath = (id: string) => `${TASKS_PATH}/${id}`;

/** Where the user sees how much AI usage is left. */
export const USAGE_PATH = "/settings/usage";

/** An answer is held this long, as the server holds it, so you can take it back. */
export const HOLD_MS = 8_000;

/** What the line to GAIA is for where there is a text to change. */
export const ASK_OR_CHANGE = "Ask or change something";

/** Said once GAIA does what you wrote in place of a change to a text. */
export const ON_IT = "GAIA is on it";
/** GAIA replies to what you asked back before you answer. */
export const LOOKING_INTO_IT = "is looking into it";

/** Tasks took over from Todos and Workflows then: anything older was one of those. */
export const TASKS_SINCE = "2026-12-23T00:00:00Z";

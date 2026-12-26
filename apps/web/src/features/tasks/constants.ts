/** The Tasks page; a task's own address is this and its id. */
export const TASKS_PATH = "/tasks";
export const taskPath = (id: string) => `${TASKS_PATH}/${id}`;

/** An answer is held this long, as the server holds it, so you can take it back. */
export const HOLD_MS = 8_000;

/** What the line to GAIA is for, where there is no text to change and where there is one. */
export const INSTEAD = "Say what to do instead";
export const CHANGE_OR_INSTEAD = "Change it, or say what to do instead";

/** Said once GAIA has an answer to its question. */
export const ON_IT = "GAIA is on it";

/** Tasks took over from Todos and Workflows then: anything older was one of those. */
export const TASKS_SINCE = "2026-12-23T00:00:00Z";

/**
 * How the phone app shows a web-only view: it opens /embed/<view> in a web view
 * and hands the data in itself, so the page needs no session and no address
 * that carries the user's content.
 */

/** The window global the page reads its data from, set before it loads. */
export const EMBED_DATA_KEY = "__GAIA_EMBED__";
/** Fired on the window when the app has replaced that data. */
export const EMBED_DATA_EVENT = "gaia:embed-data";
/** Fired on the window with the app's answer to a call. */
export const EMBED_REPLY_EVENT = "gaia:embed-reply";

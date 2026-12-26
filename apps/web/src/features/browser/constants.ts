import type { LiveViewCloseCode } from "@shared/api/generated";
import { SITE_URL } from "@/config/site";

/** Mirrors `BROWSER_PROFILE_TTL_DAYS` in apps/api/app/constants/browser.py —
 * saved-site session data auto-expires this long after its last use. */
export const SAVED_LOGIN_TTL_DAYS = 90;

/** The live-view socket closes with it when the session has ended, so a viewer
 * stops instead of minting a new link for a session that no longer exists. Typed
 * against the API's `LiveViewCloseCode`, so a changed code fails to compile. */
export const LIVE_VIEW_SESSION_GONE_CLOSE_CODE: LiveViewCloseCode = 4404;

/** It closes with this one when a chat app's link lapsed while its step still waits
 * on the user: the page offers to ask GAIA for a new link. */
export const LIVE_VIEW_LINK_LAPSED_CLOSE_CODE: LiveViewCloseCode = 4410;

/** The API the `gaia connect` tool talks to unless told otherwise — mirrors the
 * `--api` default in tools/gaia-connect/flags.go. The modal only spells out
 * `--api` when the web's own API origin differs (dev, self-hosted). */
export const GAIA_CONNECT_DEFAULT_API_ORIGIN = "https://api.heygaia.io";

/** The platform-detecting installer for the gaia-connect binary — the
 * Node-free twin of `gaia connect`, served from tools/gaia-connect/install.sh
 * the way heygaia.io/install.sh serves the CLI's. */
export const GAIA_CONNECT_INSTALL_URL = `${SITE_URL}/connect.sh`;

/** Ways to run the tool, in the order the modal offers them; `source` only
 * makes sense against a developer's localhost API. */
export const CONNECT_RUNNERS = [
  "curl",
  "npx",
  "pnpm",
  "bun",
  "source",
] as const;
export type ConnectRunner = (typeof CONNECT_RUNNERS)[number];

/** GAIA's pointer fades out once it has not pointed anywhere for this long. */
export const LIVE_CURSOR_IDLE_MS = 4000;

/** How long a click ring lives, from the press: the stream owner then retires the press, so a
 * surface that mounts later never replays it. */
export const LIVE_CLICK_RING_MS = 450;

/** How long the live page's area must hold still before the page is laid out to it. */
export const LIVE_FIT_SETTLE_MS = 150;

/** A phone or tablet: driven by a finger, with a keyboard of its own to open. */
export const TOUCH_SCREEN_QUERY = "(pointer: coarse)";

/** The longest side the host lays a page out at; a larger place shows it scaled up. Mirrors
 * BROWSER_FIT_MAX_PX in apps/api/app/constants/browser.py. */
export const LIVE_FIT_MAX_PX = 1600;

/** A press on a link whose page has not begun to leave in this long only did something on it. */
export const LIVE_PRESS_LEAVES_MS = 1500;

/** A page that began to leave and drew nothing in this long is not going to: a download, say. */
export const LIVE_LOADING_GIVES_UP_MS = 15_000;

/** The size GAIA's own pages have. Mirrors BROWSER_VIEWPORT_WIDTH and _HEIGHT there. */
export const LIVE_PAGE_SIZE = { width: 1280, height: 800 };

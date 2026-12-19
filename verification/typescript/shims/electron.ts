/**
 * electron for the desktop main-process modules the desktop models load (loader/register.mjs).
 *
 * A stand-in with exactly the calls those modules make: `app` (fixed userData, unpackaged),
 * `ipcMain` (records every handler so a model can call it as a renderer frame would),
 * `session.defaultSession` (the cookie jar's "changed" listeners and cookies set, and a `fetch` that
 * answers as a signed-in session) and empty `BrowserWindow`,
 * `screen`, `net`, `shell`. Nothing here decides anything a model checks.
 */
/** Where the app keeps its files; a repro that writes to disk points this at a temp folder. */
const USER_DATA = process.env["GAIA_SHIM_USER_DATA"] ?? "/userData";

export const app = {
  isPackaged: false,
  getPath: (_name: string): string => USER_DATA,
  getVersion: (): string => "0.0.0",
};

type Handler = (event: unknown, ...args: unknown[]) => unknown;

/**
 * Handlers the desktop code registered, by channel. Kept on globalThis so a script that loads
 * this file under another loader (tsx adds a query to the URL) still sees the same map.
 */
const shared = globalThis as { __electronShimHandlers?: Map<string, Handler> };
shared.__electronShimHandlers ??= new Map<string, Handler>();
export const handlers: Map<string, Handler> = shared.__electronShimHandlers;

export const ipcMain = {
  handle: (channel: string, handler: Handler): void => {
    handlers.set(channel, handler);
  },
  on: (channel: string, handler: Handler): void => {
    handlers.set(channel, handler);
  },
};

export type CookieChangeListener = (
  event: unknown,
  cookie: { name: string },
  cause: string,
  removed: boolean,
) => void;

/** Listeners the desktop code registered for the session cookie jar's "changed" event (on globalThis like the handlers). */
const listeners = globalThis as {
  __electronShimCookieListeners?: CookieChangeListener[];
};
listeners.__electronShimCookieListeners ??= [];
export const cookieListeners: CookieChangeListener[] =
  listeners.__electronShimCookieListeners;

export interface SetCookie {
  url: string;
  name: string;
  value: string;
}

/** Cookies the desktop code stored in the session jar, in order (kept on globalThis like the handlers). */
const jar = globalThis as { __electronShimCookies?: SetCookie[] };
jar.__electronShimCookies ??= [];
export const cookiesSet: SetCookie[] = jar.__electronShimCookies;

export const session = {
  defaultSession: {
    cookies: {
      on: (_event: string, listener: CookieChangeListener): void => {
        cookieListeners.push(listener);
      },
      set: async (cookie: SetCookie): Promise<void> => {
        cookiesSet.push(cookie);
      },
    },
    /** The signed-in session's HTTP: every call answers 200 with the user in GAIA_SHIM_SESSION_USER. */
    fetch: async (_url: string, _init?: object) => ({
      status: 200,
      ok: true,
      json: async () => ({
        user_id: process.env["GAIA_SHIM_SESSION_USER"] ?? "u1",
      }),
    }),
  },
};

export const BrowserWindow = {
  getAllWindows: (): never[] => [],
};

export const screen = {};
export const net = {};
export const shell = {};

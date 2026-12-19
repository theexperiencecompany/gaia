/**
 * electron for the desktop main-process modules the desktop models load (loader/register.mjs).
 *
 * A stand-in with exactly the calls those modules make: `app` (fixed userData, unpackaged),
 * `ipcMain` (records every handler so a model can call it as a renderer frame would),
 * `session.defaultSession.cookies` (records the "changed" listeners) and empty `BrowserWindow`,
 * `screen`, `net`, `shell`. Nothing here decides anything a model checks.
 */
const USER_DATA = "/userData";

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

/** Listeners the desktop code registered for the session cookie jar's "changed" event. */
export const cookieListeners: CookieChangeListener[] = [];

export const session = {
  defaultSession: {
    cookies: {
      on: (_event: string, listener: CookieChangeListener): void => {
        cookieListeners.push(listener);
      },
    },
  },
};

export const BrowserWindow = {
  getAllWindows: (): never[] => [],
};

export const screen = {};
export const net = {};
export const shell = {};

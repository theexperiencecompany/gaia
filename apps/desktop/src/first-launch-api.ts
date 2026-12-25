/**
 * What the first-launch page may ask of the main process, as `window.firstLaunch`.
 *
 * @module first-launch-api
 */

/** Kept out of ipc-channels.ts: a module both preloads import becomes a file neither can load. */
export const FIRST_LAUNCH_IPC = {
  wallpaper: "first-launch:wallpaper",
  pointer: "first-launch:pointer",
  ready: "first-launch:ready",
  sendCode: "first-launch:send-code",
  checkCode: "first-launch:check-code",
  google: "first-launch:google",
  signedIn: "first-launch:signed-in",
  openPage: "first-launch:open-page",
  ownServer: "first-launch:own-server",
  skip: "first-launch:skip",
  fail: "first-launch:fail",
  home: "first-launch:home",
  finish: "first-launch:finish",
} as const;

export type FirstLaunchPage = "terms" | "privacy";

/** `message` is shown to the person as it is. */
export type CodeSent = { ok: true } | { ok: false; message: string };
export type CodeChecked =
  | { ok: true; isNewUser: boolean }
  | { ok: false; message: string };

export interface FirstLaunchApi {
  /** The desktop's picture as a data URL, or null when macOS will not say which it is. */
  getWallpaper: () => Promise<string | null>;
  /** Where the pointer is in the window: they have just clicked GAIA there. */
  getPointer: () => Promise<{ x: number; y: number }>;
  /** Everything has loaded; the window may be shown. */
  ready: () => void;
  sendCode: (email: string) => Promise<CodeSent>;
  checkCode: (email: string, code: string) => Promise<CodeChecked>;
  /** Opens the browser. The opening then gives way to the ordinary window. */
  signInWithGoogle: () => void;
  onSignedIn: (listener: () => void) => void;
  openPage: (page: FirstLaunchPage) => void;
  useOwnServer: () => void;
  /** Leave the opening for the same sign-in in an ordinary window. */
  skip: () => void;
  /** The page cannot go on: open the web app's sign-in instead. */
  fail: () => void;
  /** Where GAIA lives in the menu bar, in this window's pixels. */
  getHome: () => Promise<{ x: number; y: number }>;
  /** Signed in and played out: open the app. */
  finish: () => void;
}

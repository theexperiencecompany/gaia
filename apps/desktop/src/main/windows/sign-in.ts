/**
 * Sign-In Window Module
 *
 * GAIA's own sign-in. The first time on a Mac it is the opening: a see-through
 * window over the whole screen, where GAIA arrives. After that it is the same
 * page in an ordinary window. The page is bundled, so it comes at once and
 * without a network. Whatever goes wrong in it, the web app's page opens.
 *
 * @module windows/sign-in
 */

import { join, normalize, sep } from "node:path";
import { pathToFileURL } from "node:url";
import {
  app,
  BrowserWindow,
  type BrowserWindowConstructorOptions,
  type Display,
  type IpcMainEvent,
  type IpcMainInvokeEvent,
  ipcMain,
  net,
  protocol,
  screen,
  shell,
} from "electron";
import { FIRST_LAUNCH_IPC, type SignInPage } from "../../first-launch-api";
import { getApiOrigin } from "../api-origin";
import { getTrayBounds } from "../bridge/tray";
import { takeSignIn } from "../deep-link";
import { checkCode, sendCode } from "../first-launch/email-sign-in";
import { readWallpaper } from "../first-launch/wallpaper";
import type { SignInKind } from "../first-launch/which-sign-in";
import { refuse } from "../ipc-trust";
import { getCloudOrigin } from "../server-config";
import { connectSelfHostServer } from "../server-switch";
import { updateDesktopSettings } from "../settings";
import { startSignIn } from "../sign-in-nonce";
import { appFrame } from "./app-frame";

const SCHEME = "gaia-first-launch";
/** electron-vite serves the page in development; a build reads it from disk. */
const DEV_SERVER_URL = process.env["ELECTRON_RENDERER_URL"];
const PAGE_DIR = join(import.meta.dirname, "../first-launch");
/** The page is local: this long without a word from it means it will not come. */
const LOAD_TIMEOUT_MS = 8000;
const PAGES: Record<SignInPage, string> = {
  terms: "/terms",
  privacy: "/privacy",
};

/** The page's own blue, for the moment before it has painted. */
const WINDOW_COLOUR = "#06131f";

/**
 * How it ended. The opening alone ends as "skipped", or as "google" or "page" when it opens the
 * browser: it covers the whole screen, so the ordinary window goes on from there.
 */
export type SignInEnd =
  | "signed-in"
  | "skipped"
  | "google"
  | "page"
  | "own-server"
  | "failed";

/** What the browser was opened for just now. The window then stays behind it. */
export type InBrowser = Extract<SignInEnd, "google" | "page">;

let win: BrowserWindow | null = null;
let isOpening = false;
let endWith: ((how: SignInEnd) => void) | null = null;

/** Lets the page load its own files with fetch. Must run before app.ready. */
export function registerSignInScheme(): void {
  protocol.registerSchemesAsPrivileged([
    {
      scheme: SCHEME,
      privileges: { standard: true, secure: true, supportFetchAPI: true },
    },
  ]);
}

function servePage(): void {
  protocol.handle(SCHEME, (request) => {
    const { pathname } = new URL(request.url);
    const file = normalize(join(PAGE_DIR, decodeURIComponent(pathname)));
    if (!file.startsWith(PAGE_DIR + sep))
      return new Response(null, { status: 404 });
    return net.fetch(pathToFileURL(file).href);
  });
}

export function isSignInOpen(): boolean {
  return win !== null;
}

/** Bring it to the front. */
export function showSignIn(): void {
  if (!win) return;
  if (win.isMinimized()) win.restore();
  win.show();
  app.focus({ steal: true });
}

/** End it from outside, such as from the menu bar. */
export function endSignIn(how: SignInEnd): void {
  endWith?.(how);
}

/** Take a `gaia://` link while it is open. */
export async function handleSignInLink(url: string): Promise<void> {
  const isSignedIn = await takeSignIn(url);
  showSignIn();
  if (isSignedIn) win?.webContents.send(FIRST_LAUNCH_IPC.signedIn);
}

/** The tray icon in the window's own pixels; about where it would be, when it is on another screen. */
function homeIn({ bounds }: Display): { x: number; y: number } {
  const tray = getTrayBounds();
  const x = (tray?.x ?? 0) + (tray?.width ?? 0) / 2 - bounds.x;
  const y = (tray?.y ?? 0) + (tray?.height ?? 0) / 2 - bounds.y;
  const isHere = tray?.width && x > 0 && x < bounds.width && y >= 0 && y < 60;
  return isHere ? { x, y } : { x: bounds.width * 0.72, y: 16 };
}

function registerIpc(
  page: BrowserWindow,
  display: Display,
  onReady: () => void,
  end: (how: SignInEnd) => void,
): void {
  const isPage = (event: IpcMainEvent | IpcMainInvokeEvent) =>
    event.sender === page.webContents;
  const answer = <Args extends unknown[]>(
    channel: string,
    reply: (...args: Args) => unknown,
  ) =>
    ipcMain.handle(channel, (event, ...args) =>
      isPage(event) ? reply(...(args as Args)) : refuse(),
    );
  const on = <Args extends unknown[]>(
    channel: string,
    act: (...args: Args) => void,
  ) =>
    ipcMain.on(channel, (event, ...args) => {
      if (isPage(event)) act(...(args as Args));
    });

  const openInBrowser = (url: string, what: InBrowser): void => {
    if (isOpening) end(what);
    shell.openExternal(url).catch((error: unknown) => {
      console.error("[SignIn] The browser did not open:", error);
    });
  };
  const wallpaper = isOpening ? readWallpaper(display.id) : null;
  const pointer = screen.getCursorScreenPoint();
  answer(FIRST_LAUNCH_IPC.wallpaper, () => wallpaper);
  answer(FIRST_LAUNCH_IPC.pointer, () => ({
    x: pointer.x - display.bounds.x,
    y: pointer.y - display.bounds.y,
  }));
  answer(FIRST_LAUNCH_IPC.home, () => homeIn(display));
  answer(FIRST_LAUNCH_IPC.sendCode, (email: string) => sendCode(email));
  answer(FIRST_LAUNCH_IPC.checkCode, (email: string, code: string) =>
    checkCode(email, code),
  );
  answer(FIRST_LAUNCH_IPC.connectServer, async (address: string) => {
    const connected = await connectSelfHostServer(address);
    // The app restarts from here, and the opening has been seen.
    if (connected.ok) updateDesktopSettings({ firstLaunchSeen: true });
    return connected;
  });
  on(FIRST_LAUNCH_IPC.ready, onReady);
  on(FIRST_LAUNCH_IPC.google, () => {
    const url = `${getApiOrigin()}/api/v1/oauth/login/workos/desktop?provider=google`;
    openInBrowser(startSignIn(url), "google");
  });
  on(FIRST_LAUNCH_IPC.openPage, (name: SignInPage) => {
    if (Object.hasOwn(PAGES, name))
      openInBrowser(`${getCloudOrigin()}${PAGES[name]}`, "page");
  });
  on(FIRST_LAUNCH_IPC.skip, () => end("skipped"));
  on(FIRST_LAUNCH_IPC.fail, () => end("failed"));
  on(FIRST_LAUNCH_IPC.finish, () => end("signed-in"));
}

function removeIpc(): void {
  for (const channel of Object.values(FIRST_LAUNCH_IPC)) {
    ipcMain.removeHandler(channel);
    ipcMain.removeAllListeners(channel);
  }
}

/** Over everything on one screen, the menu bar included, and see-through. */
function openingFrame({ bounds }: Display): BrowserWindowConstructorOptions {
  return {
    ...bounds,
    show: false,
    frame: false,
    transparent: true,
    hasShadow: false,
    resizable: false,
    movable: false,
    minimizable: false,
    fullscreenable: false,
    // Without it macOS keeps the window below the menu bar.
    enableLargerThanScreen: true,
    backgroundColor: "#00000000",
  };
}

/** Open it on the screen the pointer is on. Calls `onEnd` once, unless they close it or quit. */
export function openSignIn(
  kind: SignInKind,
  onEnd: (how: SignInEnd) => void,
  behind?: InBrowser,
): void {
  const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  isOpening = kind === "opening";
  servePage();
  const page = new BrowserWindow({
    ...(isOpening
      ? openingFrame(display)
      : { ...appFrame(), backgroundColor: WINDOW_COLOUR }),
    webPreferences: {
      preload: join(import.meta.dirname, "../preload/first-launch.js"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      autoplayPolicy: "no-user-gesture-required",
    },
  });
  win = page;
  if (isOpening) page.setAlwaysOnTop(true, "screen-saver");
  else page.maximize();
  page.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  page.webContents.on("will-navigate", (event) => event.preventDefault());

  const release = (): void => {
    if (win !== page) return;
    win = null;
    endWith = null;
    clearTimeout(timeout);
    app.off("before-quit", release);
    removeIpc();
    protocol.unhandle(SCHEME);
  };
  const end = (how: SignInEnd): void => {
    if (win !== page) return;
    if (isOpening) updateDesktopSettings({ firstLaunchSeen: true });
    release();
    onEnd(how);
    if (!page.isDestroyed()) page.destroy();
  };
  endWith = end;
  const giveUp = (why: string): void => {
    console.error("[SignIn] Opening the web app's page instead:", why);
    end("failed");
  };
  const timeout = setTimeout(() => giveUp("it did not load"), LOAD_TIMEOUT_MS);
  // Quitting closes the page too, and opening the app then would keep it running.
  app.once("before-quit", release);
  page.on("closed", release);
  page.on("unresponsive", () => giveUp("it stopped responding"));
  page.webContents.on("render-process-gone", (_event, { reason }) =>
    giveUp(`its page crashed (${reason})`),
  );
  registerIpc(
    page,
    display,
    () => {
      clearTimeout(timeout);
      if (isOpening) page.setBounds(display.bounds);
      if (!behind) showSignIn();
    },
    end,
  );
  const url = new URL(DEV_SERVER_URL ?? `${SCHEME}://app/index.html`);
  url.searchParams.set("as", kind);
  if (behind === "google") url.searchParams.set("waiting", behind);
  page.loadURL(url.href).catch((error: unknown) => giveUp(String(error)));
}

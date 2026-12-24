/**
 * First Launch Window Module
 *
 * GAIA's opening: one see-through window over the whole screen, where GAIA
 * arrives and the person signs in. Its page is bundled, so it plays at once and
 * without a network. Whatever goes wrong in it, the app's own window opens.
 *
 * @module windows/first-launch
 */

import { join, normalize, sep } from "node:path";
import { pathToFileURL } from "node:url";
import {
  app,
  BrowserWindow,
  type Display,
  type IpcMainEvent,
  type IpcMainInvokeEvent,
  ipcMain,
  net,
  protocol,
  screen,
  shell,
} from "electron";
import { FIRST_LAUNCH_IPC, type FirstLaunchPage } from "../../first-launch-api";
import { getApiOrigin } from "../api-origin";
import { getTrayBounds } from "../bridge/tray";
import { takeSignIn } from "../deep-link";
import { checkCode, sendCode } from "../first-launch/email-sign-in";
import { readWallpaper } from "../first-launch/wallpaper";
import { refuse } from "../ipc-trust";
import { getCloudOrigin } from "../server-config";
import { updateDesktopSettings } from "../settings";
import { startSignIn } from "../sign-in-nonce";

const SCHEME = "gaia-first-launch";
/** electron-vite serves the page in development; a build reads it from disk. */
const DEV_SERVER_URL = process.env["ELECTRON_RENDERER_URL"];
const PAGE_DIR = join(import.meta.dirname, "../first-launch");
/** The page is local: this long without a word from it means it will not come. */
const LOAD_TIMEOUT_MS = 8000;
const PAGES: Record<FirstLaunchPage, string> = {
  terms: "/terms",
  privacy: "/privacy",
};

/** How the opening ended: the app, its ordinary sign-in page, or its server form. */
export type FirstLaunchEnd = "signed-in" | "left" | "own-server";

let win: BrowserWindow | null = null;
let endWith: ((how: FirstLaunchEnd) => void) | null = null;

/** Lets the page load its own files with fetch. Must run before app.ready. */
export function registerFirstLaunchScheme(): void {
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

export function isFirstLaunchOpen(): boolean {
  return win !== null;
}

/** Bring the opening back, after it stepped aside for the browser. */
export function showFirstLaunch(): void {
  if (!win) return;
  win.show();
  app.focus({ steal: true });
}

/** Step aside: a window over everything would cover the browser too. */
function openInBrowser(url: string): void {
  win?.hide();
  void shell.openExternal(url);
}

/** End the opening from outside it, such as from the menu bar. */
export function endFirstLaunch(how: FirstLaunchEnd): void {
  endWith?.(how);
}

/** Take a `gaia://` link while the opening is up. */
export async function handleFirstLaunchLink(url: string): Promise<void> {
  const isSignedIn = await takeSignIn(url);
  showFirstLaunch();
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
  end: (how: FirstLaunchEnd) => void,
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

  const wallpaper = readWallpaper(display.id);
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
  on(FIRST_LAUNCH_IPC.ready, onReady);
  on(FIRST_LAUNCH_IPC.google, () => {
    const url = `${getApiOrigin()}/api/v1/oauth/login/workos/desktop?provider=google`;
    openInBrowser(startSignIn(url));
  });
  on(FIRST_LAUNCH_IPC.openPage, (name: FirstLaunchPage) => {
    if (Object.hasOwn(PAGES, name))
      openInBrowser(`${getCloudOrigin()}${PAGES[name]}`);
  });
  on(FIRST_LAUNCH_IPC.ownServer, () => end("own-server"));
  on(FIRST_LAUNCH_IPC.leave, () => end("left"));
  on(FIRST_LAUNCH_IPC.finish, () => end("signed-in"));
}

function removeIpc(): void {
  for (const channel of Object.values(FIRST_LAUNCH_IPC)) {
    ipcMain.removeHandler(channel);
    ipcMain.removeAllListeners(channel);
  }
}

/** Play the opening on the screen the pointer is on. Calls `onEnd` exactly once. */
export function playFirstLaunch(onEnd: (how: FirstLaunchEnd) => void): void {
  const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  servePage();
  const page = new BrowserWindow({
    ...display.bounds,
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
    webPreferences: {
      preload: join(import.meta.dirname, "../preload/first-launch.js"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      autoplayPolicy: "no-user-gesture-required",
    },
  });
  win = page;
  page.setAlwaysOnTop(true, "screen-saver");
  page.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  page.webContents.on("will-navigate", (event) => event.preventDefault());

  const release = (): void => {
    win = null;
    endWith = null;
    clearTimeout(timeout);
    app.off("before-quit", release);
    removeIpc();
    protocol.unhandle(SCHEME);
  };
  const end = (how: FirstLaunchEnd): void => {
    if (win !== page) return;
    release();
    updateDesktopSettings({ firstLaunchSeen: true });
    onEnd(how);
    if (!page.isDestroyed()) page.destroy();
  };
  endWith = end;
  // Quitting closes the page too, and opening the app then would keep it running.
  app.once("before-quit", release);
  const giveUp = (why: string): void => {
    console.error("[FirstLaunch] Opening the app instead:", why);
    end("left");
  };
  const timeout = setTimeout(() => giveUp("it did not load"), LOAD_TIMEOUT_MS);
  page.on("closed", () => end("left"));
  page.on("unresponsive", () => giveUp("it stopped responding"));
  page.webContents.on("render-process-gone", (_event, { reason }) =>
    giveUp(`its page crashed (${reason})`),
  );
  registerIpc(
    page,
    display,
    () => {
      clearTimeout(timeout);
      page.setBounds(display.bounds);
      showFirstLaunch();
    },
    end,
  );
  page
    .loadURL(DEV_SERVER_URL ?? `${SCHEME}://app/index.html`)
    .catch((error: unknown) => giveUp(String(error)));
}

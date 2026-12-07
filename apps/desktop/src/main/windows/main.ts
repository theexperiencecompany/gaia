/**
 * Main Window Module
 *
 * Creates the primary application window and manages its
 * visibility lifecycle. The window starts **hidden** and is
 * only shown once the renderer signals readiness via IPC,
 * ensuring a smooth transition from the splash screen.
 *
 * @module windows/main
 */

import { join } from "node:path";
import { BrowserWindow, type Event, screen, session, shell } from "electron";
import { getApiOrigin } from "../api-origin";
import { resourcePath } from "../resources";
import {
  getAppOrigin,
  getCloudOrigin,
  getSessionCookieName,
} from "../server-config";
import { loadServerForm } from "../server-switch";
import { getDesktopSettings } from "../settings";
import { loadAppRoute } from "./load-url";
import { MAIN_NORMAL_WIDTH, resolveNormalBounds } from "./loader-geometry";
import { classifyNavigation } from "./navigation-policy";
import { closeSplashWindow, getLoaderBounds } from "./splash";

/** Chromium's net::ERR_ABORTED: a load superseded by another navigation, not a failure. */
const ERR_ABORTED = -3;

/**
 * Guard top-level navigation of the main window. The renderer shares the
 * privileged preload bridge, so an XSS or rogue redirect to an attacker origin
 * would hand that origin our IPC surface — block navigation outside the app's
 * known-good origins (web server + API origin).
 */
function guardNavigation(event: Event, url: string): void {
  // The app's web origin, its API origin, and GAIA Cloud (which serves the
  // server form for a self-hosted setup) may drive the window.
  const allowedOrigins = new Set([
    getAppOrigin(),
    getCloudOrigin(),
    new URL(getApiOrigin()).origin,
  ]);

  const decision = classifyNavigation(url, allowedOrigins);
  if (decision === "allow") return;

  event.preventDefault();

  if (decision === "open-external") {
    shell.openExternal(url).catch((err) => {
      console.error("[Main] Failed to open external URL:", err);
    });
  }
}

/** Argument the updater relaunches with, so the app reopens where it was. */
export const OPEN_PATH_ARG = "--open-path=";

/**
 * The first route to load: the pre-update page after an update, else straight
 * to chat when a session cookie is stored (skipping the login gate's page load
 * and session check), else the login gate.
 */
async function initialRoute(): Promise<string> {
  const arg = process.argv.find((a) => a.startsWith(OPEN_PATH_ARG));
  const path = arg?.slice(OPEN_PATH_ARG.length);
  if (path?.startsWith("/") && !path.startsWith("//")) return path;
  const cookies = await session.defaultSession.cookies.get({
    url: getApiOrigin(),
    name: getSessionCookieName(),
  });
  return cookies.length > 0 ? "/c" : "/desktop-login";
}

/** Reference to the current main window (if any). */
let mainWindow: BrowserWindow | null = null;

/** Whether the main window has already been shown. */
let windowShown = false;

/** Deep-link URL queued while the window was not yet ready. */
let pendingDeepLink: string | null = null;

/**
 * Get the current main window reference.
 *
 * @returns The main `BrowserWindow`, or `null` if not yet created.
 */
export function getMainWindow(): BrowserWindow | null {
  return mainWindow;
}

/**
 * Whether the main window has been shown (splash already swapped).
 *
 * @returns `true` once {@link showMainWindow} has run for the
 *   currently alive window.
 */
export function isMainWindowShown(): boolean {
  return windowShown;
}

/**
 * Store a deep-link URL to be processed once the window is shown.
 *
 * @param url - The `gaia://…` URL to queue.
 */
export function setPendingDeepLink(url: string | null): void {
  pendingDeepLink = url;
}

/**
 * Retrieve and clear the pending deep-link URL (if any).
 *
 * @returns The queued URL, or `null`.
 */
export function consumePendingDeepLink(): string | null {
  const url = pendingDeepLink;
  pendingDeepLink = null;
  return url;
}

/**
 * Create the main application window, **hidden** (`show: false`), and load
 * the app; once the page loads, the renderer sends `window-ready`, which
 * triggers {@link showMainWindow}.
 */
export async function createMainWindow(): Promise<void> {
  // Start at the splash loader's centered bounds so the reveal is a
  // scale-up from exactly where the loader was (see showMainWindow).
  const { x, y, width, height } = getLoaderBounds();

  mainWindow = new BrowserWindow({
    x,
    y,
    width,
    height,
    minWidth: 640,
    minHeight: 400,
    show: false,
    autoHideMenuBar: true,
    titleBarStyle: "hiddenInset",
    trafficLightPosition: { x: 16, y: 16 },
    backgroundColor: "#000000",
    icon: resourcePath("icons/256x256.png"),
    webPreferences: {
      preload: join(import.meta.dirname, "../preload/index.js"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  // Closing the main window must reset the shown flag so a window
  // re-created from the Dock (macOS `activate`) can be shown again —
  // showMainWindow is one-shot per window.
  mainWindow.on("closed", () => {
    mainWindow = null;
    windowShown = false;
  });

  mainWindow.webContents.setWindowOpenHandler((details) => {
    if (
      details.url.startsWith("https://") ||
      details.url.startsWith("http://")
    ) {
      shell.openExternal(details.url);
    }
    return { action: "deny" };
  });

  // Block top-level navigation and redirects to untrusted origins, and
  // forbid embedding webviews — either would expose the preload bridge.
  mainWindow.webContents.on("will-navigate", guardNavigation);
  mainWindow.webContents.on("will-redirect", guardNavigation);
  mainWindow.webContents.on("will-attach-webview", (event) => {
    event.preventDefault();
  });

  // A failed page load would leave a blank window. A self-hosted server that
  // is down gets the server form (on GAIA Cloud) so the user can switch;
  // anything else, GAIA Cloud included, gets the bundled offline page.
  const win = mainWindow;
  win.webContents.on(
    "did-fail-load",
    (_event, errorCode, errorDescription, validatedURL, isMainFrame) => {
      if (!isMainFrame || errorCode === ERR_ABORTED) return;
      console.error(
        `[Main] Page failed to load (${errorDescription}):`,
        validatedURL,
      );
      const { selfHostOrigin } = getDesktopSettings();
      if (selfHostOrigin && validatedURL.startsWith(`${selfHostOrigin}/`)) {
        loadServerForm(win, "unreachable").catch(console.error);
        return;
      }
      win
        .loadFile(resourcePath("offline.html"), {
          query: { retry: validatedURL },
        })
        .catch(console.error);
    },
  );

  await loadAppRoute(win, await initialRoute());
}

/**
 * Show the main window, close the splash, and scale up into the full app.
 *
 * Driven by the renderer's window-ready IPC signal or by the fallback timeout.
 * Order is load-bearing: maximize() is a no-op on a still-hidden macOS window.
 *
 * @returns A deep-link URL to process now that the window is visible, or null.
 */
export function showMainWindow(): string | null {
  if (windowShown) return null;
  windowShown = true;

  console.log("[Main] showMainWindow called");

  if (!mainWindow || mainWindow.isDestroyed()) {
    console.log("[Main] Main window not available");
    return null;
  }

  mainWindow.show();
  mainWindow.focus();
  console.log("[Main] Main window shown at loader bounds");

  console.log("[Main] About to close splash window");
  closeSplashWindow();

  // Scale up into the full app: raise the minimums first so the maximised
  // size is legal, then zoom. macOS animates maximize() from the small
  // centered bounds shown above.
  mainWindow.setMinimumSize(1024, 700);
  mainWindow.maximize();
  console.log("[Main] Main window scaled to full size");

  // The zoom above maximised from the loader frame, so the first restore would
  // land on the loader size; expand once, then leave later cycles native. The
  // width guard stops the handler shrinking an already-normal-sized window.
  const win = mainWindow;
  win.once("unmaximize", () => {
    if (win.isDestroyed()) return;
    const [width = 0] = win.getSize();
    if (width >= MAIN_NORMAL_WIDTH) return;
    win.setBounds(resolveNormalBounds(screen.getPrimaryDisplay().workArea));
  });

  return consumePendingDeepLink();
}

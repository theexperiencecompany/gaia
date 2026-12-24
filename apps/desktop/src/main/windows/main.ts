/**
 * Main Window Module
 *
 * Creates the primary application window. It is shown the moment it is
 * created, on the app's dark background, and the web app paints into it.
 * The renderer's `window-ready` IPC marks it ready for deep links.
 *
 * @module windows/main
 */

import { join } from "node:path";
import { BrowserWindow, nativeTheme, screen, session } from "electron";
import { getApiOrigin } from "../api-origin";
import { resourcePath } from "../resources";
import { takeResumeRoute } from "../resume-route";
import {
  getAppOrigin,
  getCloudOrigin,
  getSessionCookieName,
} from "../server-config";
import { loadServerForm } from "../server-switch";
import { getDesktopSettings } from "../settings";
import { loadAppRoute } from "./load-url";
import { installNavigationGuards } from "./navigation-guard";
import { classifyNavigation } from "./navigation-policy";
import { resolveNormalBounds } from "./window-geometry";

/** Chromium's net::ERR_ABORTED: a load superseded by another navigation, not a failure. */
const ERR_ABORTED = -3;

/**
 * The first route to load. With a stored session cookie: the page open before
 * "Restart to update", else chat (skipping the login gate's page load and
 * session check). Without one: the login gate.
 */
async function initialRoute(): Promise<string> {
  const resumeRoute = takeResumeRoute();
  if (!(await hasSession())) return "/desktop-login";
  return resumeRoute ?? "/c";
}

/** Whether a session cookie for the loaded server is stored. */
export async function hasSession(): Promise<boolean> {
  const cookies = await session.defaultSession.cookies.get({
    url: getApiOrigin(),
    name: getSessionCookieName(),
  });
  return cookies.length > 0;
}

/** Reference to the current main window (if any). */
let mainWindow: BrowserWindow | null = null;

/** Whether the main window's renderer has signalled ready. */
let windowReady = false;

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
 * Store a deep-link URL to be processed once the window is shown.
 *
 * @param url - The `gaia://…` URL to queue.
 */
export function setPendingDeepLink(url: string | null): void {
  pendingDeepLink = url;
}

export function hasPendingDeepLink(): boolean {
  return pendingDeepLink !== null;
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
 * Create the main application window, show it at once maximised, and load
 * the app into it. Restoring lands on the centered normal frame.
 */
export async function createMainWindow(): Promise<void> {
  mainWindow = new BrowserWindow({
    ...resolveNormalBounds(screen.getPrimaryDisplay().workArea),
    minWidth: 1024,
    minHeight: 700,
    show: true,
    autoHideMenuBar: true,
    titleBarStyle: "hiddenInset",
    trafficLightPosition: { x: 16, y: 16 },
    backgroundColor: nativeTheme.shouldUseDarkColors ? "#000000" : "#f6f6f8",
    icon: resourcePath("icons/256x256.png"),
    webPreferences: {
      preload: join(import.meta.dirname, "../preload/index.js"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  mainWindow.maximize();

  // A window re-created from the Dock (macOS `activate`) signals ready again.
  mainWindow.on("closed", () => {
    mainWindow = null;
    windowReady = false;
  });

  // Block top-level navigation and redirects to untrusted origins, forbid
  // popups/webviews: any of them would inherit the privileged preload bridge.
  installNavigationGuards(mainWindow);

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
      // The server form lives on Cloud: when it cannot load either, "Try
      // again" goes back to the configured server, not to the form.
      const candidate =
        selfHostOrigin && validatedURL.startsWith(`${getCloudOrigin()}/`)
          ? `${selfHostOrigin}/`
          : validatedURL;
      const allowedOrigins = new Set([getAppOrigin(), getCloudOrigin()]);
      const retry =
        classifyNavigation(candidate, allowedOrigins) === "allow"
          ? candidate
          : `${getAppOrigin()}/`;
      win
        .loadFile(resourcePath("offline.html"), { query: { retry } })
        .catch(console.error);
    },
  );

  // Another navigation (the server form from a hidden launch) wins over the default route.
  let navigatedElsewhere = false;
  win.webContents.once("did-start-navigation", () => {
    navigatedElsewhere = true;
  });
  const route = await initialRoute();
  if (navigatedElsewhere) return;
  await loadAppRoute(win, route);
}

/**
 * Mark the main window ready, once per window. Driven by the renderer's
 * window-ready IPC signal or by the fallback timeout.
 *
 * @returns A deep-link URL queued while the page loaded, or null.
 */
export function markMainWindowReady(): string | null {
  if (windowReady) return null;
  windowReady = true;
  console.log("[Main] Main window ready");
  return consumePendingDeepLink();
}

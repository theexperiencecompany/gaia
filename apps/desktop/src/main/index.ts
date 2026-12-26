/**
 * GAIA Desktop — Main Process Entry Point
 *
 * Orchestrates the application startup in a performance-optimised
 * order:
 *
 * 1. Register the `gaia://` protocol (must happen before `app.ready`)
 * 2. Acquire single-instance lock
 * 3. On `app.ready`:
 *    a. Register IPC handlers and the updater
 *    b. Show the main window **immediately** and load the web app into it, or
 *       GAIA's own sign-in window for somebody signed out
 * 4. When the renderer signals `window-ready`, handle a queued deep link
 * 5. Only then create the hidden background surfaces (assistant popup,
 *    wake-word listener) — two extra renderers competing with the main
 *    window during boot would slow its first paint
 * 6. Fallback timeout does the same if the renderer never signals (offline page)
 *
 * @module index
 */

import { electronApp, optimizer } from "@electron-toolkit/utils";
import { app, autoUpdater, globalShortcut, session } from "electron";
import { getApiOrigin } from "./api-origin";
import { applyPersistedAppIcon } from "./app-icon";
import { setupAppMenu } from "./app-menu";
import { getBridgeHost } from "./bridge/host";
import { applyLaunchAtLogin, launchedHidden } from "./bridge/launch-at-login";
import { registerBridgeLogoutHook } from "./bridge/logout-hook";
import { createBridgeTray } from "./bridge/tray";
import { handleDeepLink } from "./deep-link";
import { type SignInKind, whichSignIn } from "./first-launch/which-sign-in";
import { registerIpcHandlers } from "./ipc";
import { registerPopupShortcut } from "./popup-shortcut";
import { registerLinuxDevProtocol, registerProtocol } from "./protocol";
import { getAppOrigin } from "./server-config";
import { loadServerForm } from "./server-switch";
import { getDesktopSettings } from "./settings";
import { setupUpdater } from "./updater";
import {
  createAssistantPopup,
  destroyAssistantPopup,
} from "./windows/assistant-popup";
import {
  createMainWindow,
  getMainWindow,
  hasPendingDeepLink,
  hasSession,
  markMainWindowReady,
  setPendingDeepLink,
} from "./windows/main";
import {
  endSignIn,
  handleSignInLink,
  type InBrowser,
  isSignInOpen,
  openSignIn,
  registerSignInScheme,
  type SignInEnd,
  showSignIn,
} from "./windows/sign-in";
import {
  createWakeListenerWindow,
  destroyWakeListenerWindow,
} from "./windows/wake-listener";

// ---------------------------------------------------------------------------
// Pre-ready setup (must run before app.ready)
// ---------------------------------------------------------------------------

// A console.* write to a pipe whose reader has gone away (terminal closed, parent
// exited) emits EPIPE/EIO, which without a listener crashes the app with a dialog.
// Only those two codes are benign; anything else still surfaces.
const ignoreBrokenPipe = (err: NodeJS.ErrnoException): void => {
  if (err.code === "EPIPE" || err.code === "EIO") return;
  throw err;
};
process.stdout.on("error", ignoreBrokenPipe);
process.stderr.on("error", ignoreBrokenPipe);

/** GPU acceleration and performance flags. */
app.commandLine.appendSwitch("enable-gpu-rasterization");
app.commandLine.appendSwitch("enable-zero-copy");
app.commandLine.appendSwitch("disable-renderer-backgrounding");

/** Register gaia:// protocol handler. */
registerProtocol();
registerLinuxDevProtocol();
registerSignInScheme();

// ---------------------------------------------------------------------------
// Single-instance lock
// ---------------------------------------------------------------------------

/** Whether the hidden background surfaces have been created. */
let backgroundSurfacesCreated = false;

/** Whether what comes with the first main window (popup shortcut, app icon) is set up. */
let mainExtrasReady = false;

/** Set when GAIA's own sign-in failed: the web app's page is used until the next launch. */
let isSignInBroken = false;

/** Set once a quit starts. The deferred popup must not be created after it: its
 * close handler dismisses instead of closing, which would cancel the quit. */
let quitting = false;

/** Tear down what would block or outlive a quit. Runs before windows close. */
function prepareForQuit(): void {
  quitting = true;
  destroyAssistantPopup();
  destroyWakeListenerWindow();
  // Drop the device offline so the backend sees a clean disconnect.
  getBridgeHost()
    .stop()
    .catch((err) => console.error("[Main] Bridge stop on quit failed:", err));
}

/** Grace period before the main window is treated as ready if the renderer
 * never signals (covers page load + hydration). */
const FALLBACK_SHOW_TIMEOUT_MS = 10_000;

/**
 * Create the hidden background surfaces (assistant popup + wake-word
 * listener). Deferred until the main window is on screen: each is a
 * full renderer process loading its own app route, and spinning them
 * up during boot competes with the main window for CPU and network
 * — directly slowing the main window's first paint.
 */
function createBackgroundSurfaces(): void {
  if (backgroundSurfacesCreated || quitting) return;

  try {
    createAssistantPopup();
    if (getDesktopSettings().wakeWordEnabled) {
      createWakeListenerWindow();
    }
    // Mark created only after construction succeeds — otherwise a synchronous
    // failure would latch the flag and leave the popup permanently absent,
    // turning the global shortcut into a silent no-op for the whole session.
    backgroundSurfacesCreated = true;
  } catch (err) {
    console.error("[Main] Failed to create background surfaces:", err);
  }
}

/** Delay after the main window appears before spinning up the hidden background
 * surfaces. Each is a full renderer loading its own route; starting them the
 * instant the user first sees the window steals CPU and network from the visible window's first interaction (chat load). A short defer keeps
 * that first moment snappy — the popup/wake-word are not needed immediately. */
const BACKGROUND_SURFACES_DELAY_MS = 2_000;

/** Schedule {@link createBackgroundSurfaces} shortly after the main window is on
 * screen, deferred so it does not contend with first interaction. Idempotent via
 * the guard in createBackgroundSurfaces. */
function scheduleBackgroundSurfaces(): void {
  setTimeout(createBackgroundSurfaces, BACKGROUND_SURFACES_DELAY_MS);
}

/** Set up what the first main window brings with it. */
function setUpMainExtras(): void {
  if (mainExtrasReady) return;
  mainExtrasReady = true;
  applyPersistedAppIcon();
  // Safe before the popup windows exist — toggling is a guarded no-op until
  // createBackgroundSurfaces() runs.
  registerPopupShortcut();
}

/** Bring the main window to the front, creating it when there is none. */
function openMainWindow(): void {
  const win = getMainWindow();
  if (win && !win.isDestroyed()) {
    if (win.isMinimized()) win.restore();
    win.show();
    win.focus();
    return;
  }

  // The window's first requests go to these two; open the connections now.
  session.defaultSession.preconnect({ url: getAppOrigin() });
  session.defaultSession.preconnect({ url: getApiOrigin() });

  createMainWindow(replaceMainWithSignIn).catch(console.error);
  setUpMainExtras();

  setTimeout(() => {
    if (!getMainWindow()) return;
    const pendingUrl = markMainWindowReady();
    if (pendingUrl) void handleDeepLink(pendingUrl, getMainWindow());
    scheduleBackgroundSurfaces();
  }, FALLBACK_SHOW_TIMEOUT_MS);
}

function startSignIn(kind: SignInKind, behind?: InBrowser): void {
  openSignIn(kind, afterSignIn, behind);
}

/** GAIA's own sign-in is over: open what comes next. */
function afterSignIn(how: SignInEnd): void {
  if (how === "skipped") {
    startSignIn("window");
    return;
  }
  if (how === "google" || how === "page") {
    startSignIn("window", how);
    return;
  }
  if (how === "own-server") {
    openServerForm();
    return;
  }
  if (how === "failed") isSignInBroken = true;
  openMainWindow();
}

/** They signed out, or their session ran out: the web app is on its login page. */
function replaceMainWithSignIn(): void {
  if (isSignInBroken || isSignInOpen()) return;
  startSignIn("window");
  getMainWindow()?.destroy();
}

/** Open the app for whoever is here: GAIA's own sign-in, or the web app. */
async function openApp(): Promise<void> {
  const kind = await whichSignIn({
    platform: process.platform,
    settings: getDesktopSettings(),
    hasPendingLink: hasPendingDeepLink(),
    hasSession,
  });
  if (isSignInOpen()) return;
  if (kind && !isSignInBroken) startSignIn(kind);
  else openMainWindow();
}

/** Bring GAIA to the front: the window that is open, or the one that should be. */
function openMainSurface(): void {
  // A hidden launch leaves the Dock hidden; a window is coming now.
  if (process.platform === "darwin") app.dock?.show();
  if (isSignInOpen()) showSignIn();
  else if (getMainWindow()) openMainWindow();
  else openApp().catch(console.error);
}

/** Bring up the main window on the server form, from the tray's
 * "Change Server…". */
function openServerForm(): void {
  if (isSignInOpen()) {
    endSignIn("own-server");
    return;
  }
  if (process.platform === "darwin") app.dock?.show();
  openMainWindow();
  const win = getMainWindow();
  if (win) loadServerForm(win, "choose").catch(console.error);
}

/** Take a `gaia://` link to whichever window is waiting for it. */
function openLink(url: string): void {
  if (isSignInOpen()) {
    handleSignInLink(url).catch(console.error);
    return;
  }
  const win = getMainWindow();
  if (win) void handleDeepLink(url, win);
  else setPendingDeepLink(url);
}

/** If this Mac is paired and auto-start is on, bring the tunnel up on launch so
 * the device comes back online without a manual toggle. */
async function maybeAutoStartBridge(): Promise<void> {
  if (!getDesktopSettings().bridgeAutoStart) return;
  const host = getBridgeHost();
  host.configureStateDir();
  if (!host.status().paired) return;
  try {
    await host.start();
  } catch (err) {
    console.error("[Main] Bridge auto-start failed:", err);
  }
}

const gotTheLock = app.requestSingleInstanceLock();

if (!gotTheLock) {
  app.quit();
} else {
  // Windows/Linux: a second instance was launched (e.g. via deep link)
  app.on("second-instance", (_event, commandLine) => {
    console.log("[Main] Second instance detected");

    const url = commandLine.find((arg) => arg.startsWith("gaia://"));
    if (url) openLink(url);
    openMainSurface();
  });

  // macOS: deep link while the app is already running
  app.on("open-url", (event, url) => {
    event.preventDefault();
    console.log("[Main] open-url event received");
    openLink(url);
  });

  // -----------------------------------------------------------------------
  // Main startup sequence
  // -----------------------------------------------------------------------

  app.whenReady().then(() => {
    electronApp.setAppUserModelId("io.heygaia.desktop");

    // Non-blocking setup (runs in every launch mode, hidden included).
    setupUpdater();
    setupAppMenu();

    app.on("browser-window-created", (_, window) => {
      optimizer.watchWindowShortcuts(window);
    });

    registerIpcHandlers(() => {
      const pendingUrl = markMainWindowReady();
      if (pendingUrl) void handleDeepLink(pendingUrl, getMainWindow());
      scheduleBackgroundSurfaces();
    });

    // Boot before the bridge/tray setup below: that does synchronous disk reads and
    // a macOS login-item call, and nothing in it is needed to paint the window.
    // A --hidden login launch stays tray-only: no window or Dock icon.
    if (launchedHidden()) {
      if (process.platform === "darwin") app.dock?.hide();
    } else {
      openApp().catch(console.error);
    }

    // Watch the session cookie so signing out tears down the bridge device (R5),
    // and reconcile the stored binding against the current session on launch.
    registerBridgeLogoutHook();

    // Always-on bridge surfaces: the tray, the login item mirrored from the
    // stored preference, and (when paired + enabled) an auto-started tunnel —
    // all independent of whether a window is shown.
    createBridgeTray({
      onOpen: openMainSurface,
      onChangeServer: openServerForm,
    });
    applyLaunchAtLogin(getDesktopSettings().launchAtLogin);
    void maybeAutoStartBridge();

    // macOS Dock click / relaunch: open (or re-create) the main window. The
    // hidden background surfaces mean "no windows left" never happens, so this
    // acts on the main window itself.
    app.on("activate", openMainSurface);

    // Check for deep link in launch args (Windows/Linux cold start)
    const deepLinkArg = process.argv.find((arg) => arg.startsWith("gaia://"));
    if (deepLinkArg) {
      console.log("[Main] Deep link from command line received");
      setPendingDeepLink(deepLinkArg);
    }
  });

  // -----------------------------------------------------------------------
  // App lifecycle
  // -----------------------------------------------------------------------

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });

  app.on("will-quit", () => {
    globalShortcut.unregisterAll();
  });

  app.on("before-quit", prepareForQuit);
  // Squirrel.Mac closes every window before before-quit fires, so the
  // popup's dismiss-on-close guard would cancel "Restart to update".
  autoUpdater.on("before-quit-for-update", prepareForQuit);
}

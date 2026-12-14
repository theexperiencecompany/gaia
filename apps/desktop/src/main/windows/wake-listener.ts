/**
 * Wake-Word Listener Window Module
 *
 * A hidden, never-shown renderer that runs the on-device "Hey GAIA"
 * wake-word pipeline (`/wake-listener` web route) for the lifetime of
 * the app. On detection the route sends the `wake-word-detected` IPC
 * message, which the main process answers by showing the assistant
 * popup.
 *
 * @module windows/wake-listener
 */

import { join } from "node:path";
import { BrowserWindow, systemPreferences } from "electron";
import { updateDesktopSettings } from "../settings";
import { loadBackgroundRoute } from "./load-url";
import { installNavigationGuards } from "./navigation-guard";

/** Reference to the listener window (if created). */
let listenerWindow: BrowserWindow | null = null;

/**
 * Request microphone access on macOS without blocking — the OS dialog
 * can stay open indefinitely. A denial only disables the wake word;
 * the popup remains reachable via the global shortcut.
 */
function requestMicrophoneAccess(): void {
  if (process.platform !== "darwin") return;

  systemPreferences
    .askForMediaAccess("microphone")
    .then((granted) => {
      if (!granted) {
        console.warn(
          "[Main] Microphone access denied — wake word disabled (shortcut still works)",
        );
      }
    })
    .catch((err) => {
      console.error("[Main] Microphone access request failed:", err);
    });
}

/**
 * Create the hidden wake-word listener window. Its route loads in the
 * background and keeps retrying while offline, so this returns at once.
 */
export function createWakeListenerWindow(): void {
  if (listenerWindow && !listenerWindow.isDestroyed()) return;
  requestMicrophoneAccess();

  listenerWindow = new BrowserWindow({
    width: 0,
    height: 0,
    show: false,
    skipTaskbar: true,
    webPreferences: {
      preload: join(import.meta.dirname, "../preload/index.js"),
      sandbox: true,
      contextIsolation: true,
      nodeIntegration: false,
      // Keep the audio pipeline running while hidden.
      backgroundThrottling: false,
    },
  });
  installNavigationGuards(listenerWindow);

  listenerWindow.on("closed", () => {
    listenerWindow = null;
  });

  loadBackgroundRoute(listenerWindow, "/wake-listener").catch(console.error);
}

/** Destroy the listener window (wake word turned off, or app shutdown). */
export function destroyWakeListenerWindow(): void {
  if (listenerWindow && !listenerWindow.isDestroyed()) {
    listenerWindow.destroy();
    listenerWindow = null;
  }
}

/** Persist the wake-word preference and start or stop the listener to match. */
export function setWakeWordEnabled(enabled: boolean): void {
  updateDesktopSettings({ wakeWordEnabled: enabled });
  if (enabled) createWakeListenerWindow();
  else destroyWakeListenerWindow();
}

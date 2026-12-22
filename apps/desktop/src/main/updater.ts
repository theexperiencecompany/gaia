/**
 * Background updates. electron-updater checks GitHub releases and downloads
 * (and verifies) the new build silently; the sidebar pill, the app menu and
 * the tray then offer "Restart to update", which installs it, relaunches and
 * reopens the same page. On macOS this goes through Squirrel.Mac, which only
 * accepts an update signed by the same Developer ID, so releases must be
 * signed (desktop-release.yml enforces it).
 *
 * @module updater
 */

import type { DesktopUpdateState } from "@gaia/shared/desktop-tools";
import { app, BrowserWindow, ipcMain } from "electron";
import pkg from "electron-updater";
import { IPC } from "../ipc-channels";
import { isTrustedIpcSender, refuse } from "./ipc-trust";
import { clearResumeRoute, saveResumeRoute } from "./resume-route";
import { getMainWindow } from "./windows/main";

const { autoUpdater } = pkg;

const FIRST_CHECK_DELAY_MS = 10_000;
const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000;

let state: DesktopUpdateState = { readyVersion: null, installing: false };
const listeners = new Set<(state: DesktopUpdateState) => void>();

function setState(next: DesktopUpdateState): void {
  state = next;
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isDestroyed()) win.webContents.send(IPC.updateStateChanged, state);
  }
  for (const listener of listeners) listener(state);
}

export function getUpdateState(): DesktopUpdateState {
  return state;
}

/** Call `listener` on every update-state change; returns an unsubscribe. */
export function onUpdateStateChange(
  listener: (state: DesktopUpdateState) => void,
): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function abortInstall(err: unknown): void {
  console.error("[Updater] Install failed:", err);
  setState({ ...state, installing: false });
  clearResumeRoute();
}

/** Install the downloaded update, relaunch and reopen the current page. */
export function restartToUpdate(): void {
  if (!state.readyVersion) throw new Error("No update is ready to install");
  if (state.installing) return;
  console.log(`[Updater] Installing ${state.readyVersion}`);
  setState({ ...state, installing: true });
  try {
    const main = getMainWindow();
    if (main && !main.isDestroyed()) saveResumeRoute(main.webContents.getURL());
    autoUpdater.quitAndInstall(true, true);
  } catch (err) {
    abortInstall(err);
  }
}

/** Start background checks and register the update IPC. Packaged builds only. */
export function setupUpdater(): void {
  ipcMain.handle(IPC.updateGetState, (event) =>
    isTrustedIpcSender(event) ? state : refuse(),
  );
  ipcMain.handle(IPC.updateRestart, (event) =>
    isTrustedIpcSender(event) ? restartToUpdate() : refuse(),
  );
  if (!app.isPackaged) return;

  autoUpdater.autoDownload = true;

  autoUpdater.on("update-downloaded", (event) => {
    console.log("[Updater] Downloaded", event.version);
    setState({ readyVersion: event.version, installing: false });
  });

  autoUpdater.on("error", (err) => {
    if (state.installing) {
      abortInstall(err);
      return;
    }
    console.error("[Updater]", err.message);
  });

  const check = (): void => {
    autoUpdater.checkForUpdates().catch((err: Error) => {
      console.error("[Updater] Check failed:", err.message);
    });
  };
  setTimeout(check, FIRST_CHECK_DELAY_MS);
  setInterval(check, CHECK_INTERVAL_MS);
}

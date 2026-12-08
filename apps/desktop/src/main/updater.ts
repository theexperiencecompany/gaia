/**
 * Background updates. electron-updater checks GitHub releases and downloads
 * (and verifies) the new build silently; the web app's sidebar then offers
 * "Restart to update", which installs it and relaunches. On macOS this goes
 * through Squirrel.Mac, which only accepts an update signed by the same
 * Developer ID, so releases must be signed (desktop-release.yml enforces it).
 *
 * @module updater
 */

import type { DesktopUpdateState } from "@gaia/shared/desktop-tools";
import { app, BrowserWindow, ipcMain } from "electron";
import pkg from "electron-updater";
import { IPC } from "../ipc-channels";

const { autoUpdater } = pkg;

const FIRST_CHECK_DELAY_MS = 10_000;
const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000;

let state: DesktopUpdateState = { readyVersion: null };

function setState(next: DesktopUpdateState): void {
  state = next;
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isDestroyed()) win.webContents.send(IPC.updateStateChanged, state);
  }
}

/** Install the downloaded update and relaunch; throws back to the renderer if none is ready. */
function restartToUpdate(): void {
  if (!state.readyVersion) throw new Error("No update is ready to install");
  console.log(`[Updater] Installing ${state.readyVersion}`);
  autoUpdater.quitAndInstall(true, true);
}

/** Start background checks and register the update IPC. Packaged builds only. */
export function setupUpdater(): void {
  ipcMain.handle(IPC.updateGetState, () => state);
  ipcMain.handle(IPC.updateRestart, restartToUpdate);
  if (!app.isPackaged) return;

  autoUpdater.autoDownload = true;

  autoUpdater.on("update-downloaded", (event) => {
    console.log("[Updater] Downloaded", event.version);
    setState({ readyVersion: event.version });
  });

  autoUpdater.on("error", (err) => {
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

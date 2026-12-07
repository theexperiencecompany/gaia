/**
 * Background updates. electron-updater checks GitHub releases and downloads
 * (and sha512-verifies) the new build silently; the web app's sidebar then
 * offers "Restart to update", which installs it and reopens on the same page.
 *
 * macOS installs without Squirrel.Mac: Squirrel only accepts an update signed
 * by the same Developer ID, so on an ad-hoc signed build its restart never
 * fired. Instead the verified zip is unpacked into a staging dir, renamed over
 * the running bundle (macOS allows renaming a running app), and Electron's own
 * relaunch starts the new bundle once this process has exited.
 *
 * @module updater
 */

import { execFile } from "node:child_process";
import { renameSync } from "node:fs";
import { access, constants, mkdir } from "node:fs/promises";
import { basename, dirname, join, resolve } from "node:path";
import { promisify } from "node:util";
import type { DesktopUpdateState } from "@gaia/shared/desktop-tools";
import { app, BrowserWindow, ipcMain } from "electron";
import pkg from "electron-updater";
import { promises as originalFs } from "original-fs";
import { IPC } from "../ipc-channels";
import { getMainWindow, OPEN_PATH_ARG } from "./windows/main";

const { autoUpdater } = pkg;
const execFileAsync = promisify(execFile);

const FIRST_CHECK_DELAY_MS = 10_000;
const CHECK_INTERVAL_MS = 6 * 60 * 60 * 1000;

let state: DesktopUpdateState = { readyVersion: null };
let stagedMacApp: string | null = null;

/** Where a downloaded macOS build is unpacked, and the replaced bundle parked. */
function stagingDir(): string {
  return join(app.getPath("userData"), "update-staging");
}

/** The running .app bundle (…/GAIA.app/Contents/MacOS/GAIA → …/GAIA.app). */
function macAppBundle(): string {
  return resolve(app.getPath("exe"), "../../..");
}

async function isWritable(path: string): Promise<boolean> {
  try {
    await access(path, constants.W_OK);
    return true;
  } catch {
    return false;
  }
}

function setState(next: DesktopUpdateState): void {
  state = next;
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isDestroyed()) win.webContents.send(IPC.updateStateChanged, state);
  }
}

/** Empty the staging dir; also clears the bundle an install replaced. */
async function clearStaging(): Promise<void> {
  // Electron's fs treats a bundle's app.asar as a folder and cannot delete it.
  // Spotlight and Gatekeeper may still be scanning a staged bundle.
  await originalFs.rm(stagingDir(), {
    recursive: true,
    force: true,
    maxRetries: 5,
  });
}

/** Unpack the verified zip into the staging dir; returns the staged .app. */
async function stageMacUpdate(zipPath: string): Promise<string> {
  await clearStaging();
  await mkdir(stagingDir(), { recursive: true });
  await execFileAsync("/usr/bin/ditto", ["-x", "-k", zipPath, stagingDir()]);
  return join(stagingDir(), basename(macAppBundle()));
}

/** The app path to reopen on: the main window's current route. */
function currentPath(): string {
  const url = getMainWindow()?.webContents.getURL();
  if (!url?.startsWith("http")) return "/c";
  const { pathname, search } = new URL(url);
  return `${pathname}${search}`;
}

/** Swap the staged bundle in place of the running one; the old one is parked in staging. */
function installMacUpdate(staged: string): void {
  const bundle = macAppBundle();
  const parked = join(stagingDir(), "previous.app");
  renameSync(bundle, parked);
  try {
    renameSync(staged, bundle);
  } catch (err) {
    renameSync(parked, bundle);
    throw err;
  }
}

/** Install the downloaded update and relaunch; throws back to the renderer if it cannot. */
function restartToUpdate(): void {
  if (!state.readyVersion) throw new Error("No update is ready to install");
  console.log(`[Updater] Installing ${state.readyVersion}`);
  if (process.platform !== "darwin") {
    autoUpdater.quitAndInstall(true, true);
    return;
  }
  if (!stagedMacApp) throw new Error("The update was not staged");
  installMacUpdate(stagedMacApp);
  stagedMacApp = null;
  // process.execPath still names the bundle path, which now holds the new build.
  app.relaunch({ args: [`${OPEN_PATH_ARG}${currentPath()}`] });
  app.quit();
}

/** Start background checks and register the update IPC. Packaged builds only. */
export function setupUpdater(): void {
  ipcMain.handle(IPC.updateGetState, () => state);
  ipcMain.handle(IPC.updateRestart, restartToUpdate);
  if (!app.isPackaged) return;

  autoUpdater.autoDownload = true;
  // Squirrel.Mac never installs an ad-hoc signed build; installMacUpdate does.
  autoUpdater.autoInstallOnAppQuit = process.platform !== "darwin";

  if (process.platform === "darwin") {
    clearStaging().catch((err) => {
      console.error("[Updater] Clearing staging failed:", err);
    });
  }

  autoUpdater.on("update-downloaded", (event) => {
    console.log("[Updater] Downloaded", event.version);
    if (process.platform !== "darwin") {
      setState({ readyVersion: event.version });
      return;
    }
    const bundle = macAppBundle();
    Promise.all([isWritable(bundle), isWritable(dirname(bundle))])
      .then(async ([bundleWritable, parentWritable]) => {
        if (!bundleWritable || !parentWritable) {
          console.error("[Updater] App location is not writable:", bundle);
          return;
        }
        stagedMacApp = await stageMacUpdate(event.downloadedFile);
        setState({ readyVersion: event.version });
      })
      .catch((err) => console.error("[Updater] Staging failed:", err));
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

/**
 * Navigate a window to a route on the app's web origin (see server-config).
 * In dev the origin is the `nx dev web` server started alongside Electron, so
 * loading waits until it accepts connections.
 *
 * @module windows/load-url
 */

import { createConnection } from "node:net";
import type { BrowserWindow } from "electron";
import {
  DEV_SERVER_PORT,
  getAppOrigin,
  getCloudOrigin,
  isProductionBuild,
} from "../server-config";

const DEV_POLL_INTERVAL_MS = 100;
const DEV_MAX_ATTEMPTS = 100;
const BACKGROUND_RETRY_INTERVAL_MS = 15_000;

function probeDevServer(): Promise<boolean> {
  return new Promise<boolean>((resolve) => {
    const socket = createConnection({
      port: DEV_SERVER_PORT,
      host: "localhost",
    });
    const done = (up: boolean): void => {
      socket.destroy();
      resolve(up);
    };
    socket.once("connect", () => done(true));
    socket.once("error", () => done(false));
    setTimeout(() => done(false), DEV_POLL_INTERVAL_MS);
  });
}

async function waitForDevServer(): Promise<void> {
  for (let i = 0; i < DEV_MAX_ATTEMPTS; i++) {
    if (await probeDevServer()) return;
    await new Promise((resolve) => setTimeout(resolve, DEV_POLL_INTERVAL_MS));
  }
  console.warn("[Main] Dev server did not come up, loading anyway");
}

async function waitForOrigin(origin: string): Promise<void> {
  if (!isProductionBuild() && origin === getCloudOrigin()) {
    await waitForDevServer();
  }
}

async function loadOn(
  win: BrowserWindow,
  origin: string,
  path: string,
): Promise<void> {
  await waitForOrigin(origin);
  if (win.isDestroyed()) return;
  try {
    await win.loadURL(`${origin}${path}`);
  } catch (err) {
    // A failed main-frame load is handled by the window's did-fail-load.
    console.error(`[Main] Failed to load ${origin}${path}:`, err);
  }
}

/**
 * Load a hidden window's route and keep trying until it loads or the window
 * is destroyed, so one started offline recovers once the network is back.
 */
export async function loadBackgroundRoute(
  win: BrowserWindow,
  path: string,
): Promise<void> {
  const origin = getAppOrigin();
  await waitForOrigin(origin);
  while (!win.isDestroyed()) {
    try {
      await win.loadURL(`${origin}${path}`);
      return;
    } catch (err) {
      console.error(`[Main] Failed to load ${path}, retrying:`, err);
      await new Promise((resolve) =>
        setTimeout(resolve, BACKGROUND_RETRY_INTERVAL_MS),
      );
    }
  }
}

/** Navigate `win` to `path` on the app's web origin. */
export function loadAppRoute(win: BrowserWindow, path: string): Promise<void> {
  return loadOn(win, getAppOrigin(), path);
}

/** Navigate `win` to `path` on GAIA Cloud, even when a self-hosted server is chosen. */
export function loadCloudRoute(
  win: BrowserWindow,
  path: string,
): Promise<void> {
  return loadOn(win, getCloudOrigin(), path);
}

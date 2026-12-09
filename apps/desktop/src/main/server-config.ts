/**
 * Which web app the desktop windows load: a chosen self-hosted server, else
 * GAIA Cloud (heygaia.io when packaged, the `nx dev web` server in dev).
 *
 * @module server-config
 */

import {
  LOCAL_SESSION_COOKIE,
  WOS_SESSION_COOKIE,
} from "@gaia/shared/utils/sessionCookies";
import { app } from "electron";
import { getDesktopSettings } from "./settings";

/** Default port the external Next.js dev server (`nx dev web`) listens on. */
const DEFAULT_DEV_SERVER_PORT = 3000;

/**
 * Port the external Next.js dev server (`nx dev web`) listens on.
 *
 * Honors `WEB_PORT` because a worktree allocates its own web port
 * (`mise run wt:env` → `.env.worktree`); hardcoding 3000 pointed Electron at a
 * dead port and the window failed with `ERR_CONNECTION_REFUSED`.
 */
export const DEV_SERVER_PORT = Number.parseInt(
  process.env["WEB_PORT"] ?? `${DEFAULT_DEV_SERVER_PORT}`,
  10,
);

/** Origin of the external Next.js dev server. */
const DEV_SERVER_ORIGIN = `http://localhost:${DEV_SERVER_PORT}`;

/** GAIA Cloud's web app, which a packaged build loads directly. */
const CLOUD_WEB_ORIGIN = "https://heygaia.io";

/** Whether this is a packaged (or explicitly production) build. */
export function isProductionBuild(): boolean {
  return process.env["NODE_ENV"] === "production" || app.isPackaged;
}

/** GAIA Cloud's web origin for this build. */
export function getCloudOrigin(): string {
  return isProductionBuild() ? CLOUD_WEB_ORIGIN : DEV_SERVER_ORIGIN;
}

/** The web origin every app window loads: the self-hosted server when one is chosen. */
export function getAppOrigin(): string {
  return getDesktopSettings().selfHostOrigin ?? getCloudOrigin();
}

/** The session cookie the loaded server sets: WorkOS on GAIA Cloud, local on a self-hosted server. */
export function getSessionCookieName(): string {
  return getDesktopSettings().selfHostOrigin
    ? LOCAL_SESSION_COOKIE
    : WOS_SESSION_COOKIE;
}

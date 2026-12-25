/**
 * Deep Link Handler Module
 *
 * Processes `gaia://` URLs received from the OS — typically OAuth
 * callbacks triggered after the user authenticates in the system
 * browser.
 *
 * URL format: `gaia://auth/callback?token=<jwt>&nonce=<nonce>` (success)
 *             `gaia://auth/callback?error=<message>` (failure)
 *
 * @module deep-link
 */

import { WOS_SESSION_COOKIE } from "@gaia/shared/utils/sessionCookies";
import { type BrowserWindow, session } from "electron";
import { IPC } from "../ipc-channels";
import { getApiOrigin } from "./api-origin";
import { getAppOrigin } from "./server-config";
import { getDesktopSettings } from "./settings";
import { finishSignIn } from "./sign-in-nonce";

/** Pause after storing the session cookie so the renderer's redirect
 * spinner paints before the main window navigates away. */
const AUTH_SPINNER_DELAY_MS = 1200;

/** How long the API's own session cookie lives. */
const SESSION_MAX_AGE_SECONDS = 60 * 60 * 24 * 7;

type SignInCallback =
  | { kind: "token"; token: string }
  | { kind: "error"; error: string };

/**
 * Read a browser sign-in's answer out of a `gaia://` URL. Null for any other link, and for a
 * token this app did not ask for.
 */
function readSignIn(url: string): SignInCallback | null {
  const urlObj = new URL(url);
  console.log(
    "[Main] Deep link received:",
    `${urlObj.protocol}//${urlObj.hostname}${urlObj.pathname}`,
  );
  if (urlObj.hostname !== "auth" || urlObj.pathname !== "/callback")
    return null;
  // The browser handoff is GAIA Cloud's WorkOS sign-in; a self-hosted server
  // signs in inside the window, so a stray callback must not touch its session.
  if (getDesktopSettings().selfHostOrigin) {
    console.log(
      "[Main] Ignoring GAIA Cloud auth callback on a self-host server",
    );
    return null;
  }
  const error = urlObj.searchParams.get("error");
  if (error) return { kind: "error", error };
  const token = urlObj.searchParams.get("token");
  if (!token) return null;
  if (!finishSignIn(urlObj.searchParams.get("nonce"))) {
    console.warn("[Main] Ignoring a sign-in this app did not start");
    return null;
  }
  return { kind: "token", token };
}

/**
 * Handle an incoming `gaia://` deep-link URL. On an `error` query param,
 * navigates to `/login?error=…`; on a `token` answering a sign-in this app started, stores a `wos_session` cookie on
 * the API origin and navigates to `/c`.
 */
export async function handleDeepLink(
  url: string,
  mainWindow: BrowserWindow | null,
): Promise<void> {
  try {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    const answer = readSignIn(url);
    if (!answer) return;
    if (answer.kind === "error") {
      console.log("[Main] Auth error:", answer.error);
      mainWindow.loadURL(
        `${getAppOrigin()}/login?error=${encodeURIComponent(answer.error)}`,
      );
      return;
    }
    await storeSessionAndRedirect(answer.token, mainWindow);
  } catch (err) {
    console.error("[Main] Failed to parse deep link:", err);
  }
}

/**
 * Take a browser sign-in's answer with no window to redirect: the first launch plays on by itself.
 *
 * @returns Whether the app is signed in now.
 */
export async function takeSignIn(url: string): Promise<boolean> {
  const answer = readSignIn(url);
  if (answer?.kind !== "token") return false;
  await storeSession(answer.token);
  return true;
}

/** Store a WorkOS session as the cookie the API and the web app read. */
export async function storeSession(token: string): Promise<void> {
  const apiOrigin = getApiOrigin();
  await session.defaultSession.cookies.set({
    url: apiOrigin,
    name: WOS_SESSION_COOKIE,
    value: token,
    httpOnly: true,
    // The web app and API are same-site (heygaia.io / api.heygaia.io, or
    // localhost in dev), matching the API's own SameSite=Lax session cookie.
    secure: apiOrigin.startsWith("https://"),
    sameSite: "lax",
    expirationDate: Math.floor(Date.now() / 1000) + SESSION_MAX_AGE_SECONDS,
  });
}

/**
 * Store the session cookie on the API origin, flash the redirect spinner,
 * then navigate the main window to the chat view. The window can be torn
 * down during the spinner pause, so re-check before navigating.
 */
async function storeSessionAndRedirect(
  token: string,
  mainWindow: BrowserWindow,
): Promise<void> {
  console.log("[Main] Auth token received, storing as cookie");
  await storeSession(token);

  // Notify the renderer so it can show a redirecting spinner.
  mainWindow.webContents.send(IPC.authRedirecting);

  // Brief pause to let the spinner render before navigating away.
  await new Promise((resolve) => setTimeout(resolve, AUTH_SPINNER_DELAY_MS));

  const appOrigin = getAppOrigin();
  if (!mainWindow.isDestroyed()) {
    mainWindow.loadURL(`${appOrigin}/c`);
  }
}

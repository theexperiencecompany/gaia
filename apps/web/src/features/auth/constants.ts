import {
  LOCAL_SESSION_COOKIE,
  WOS_SESSION_COOKIE,
} from "@shared/utils/sessionCookies";

export const SESSION_RESUMED_KEY = "gaia_session_resumed_tracked";

/** Session cookies the API sets on sign-in: WorkOS, then local (self-host) auth. */
export const SESSION_COOKIES = [
  WOS_SESSION_COOKIE,
  LOCAL_SESSION_COOKIE,
] as const;

/** Said on the card to somebody back from a sign-in elsewhere that did not work. */
export const SIGN_IN_FAILED =
  "That didn’t go through. Try again, or use your email.";

/** Signs in or signs up: both pages show the same card, which finds out which it is. */
export const LOGIN_PATH = "/login";
export const SIGNUP_PATH = "/signup";
/** Where middleware.ts sends a /login visit whose query says something. The address stays /login. */
export const LOGIN_RETURN_PATH = "/login/return";
/** The same card inside the desktop app, where Google has to open in a browser. */
export const DESKTOP_LOGIN_PATH = "/desktop-login";

const AUTH_PAGES = [LOGIN_PATH, SIGNUP_PATH];
export const PUBLIC_PAGES = [...AUTH_PAGES, "/terms", "/privacy", "/contact"];

/**
 * Signed-in routes that render before the plan allows the app: the wizard and
 * its paywall, the OAuth landing, the self-host setup. They call no paid API.
 */
export const UNPAID_APP_ROUTES = ["/onboarding", "/redirect", "/setup"];

/**
 * Where an account is deleted. Open to everyone signed in: neither onboarding nor the
 * plans may stand between a person and leaving.
 */
export const ACCOUNT_PATH = "/settings/account";

/** The shortest password a local (self-host) account accepts; the API enforces the same. */
export const MIN_PASSWORD_LENGTH = 8;

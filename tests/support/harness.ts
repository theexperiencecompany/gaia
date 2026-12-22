/**
 * Shared plumbing for the GAIA screen flows.
 *
 * Everything here rides the dev harness: the API's dev auth bypass means every
 * page load is already authenticated, and the dev router
 * (`/api/v1/dev/*`, only mounted when `ENV=development` + `DEV_AUTH_BYPASS_EMAIL`
 * is set) lets us mint + seed a deterministic user with no WorkOS login.
 *
 * Ports honor `WEB_PORT` / `API_PORT` so per-worktree ports from `.env.worktree`
 * (see `mise run wt:env`) work without edits.
 */

import type { Screen } from "@e2e-dev/core";
import type { Browser, WebApp } from "@e2e-dev/web";
import { apiBaseUrl } from "./flows/api";

/** The three fixtures every screen flow drives: the active tab is whichever tab is active in `browser`. */
export interface View {
  readonly app: WebApp;
  readonly screen: Screen;
  readonly browser: Browser;
}

const WEB_PORT = process.env.WEB_PORT ?? "3000";

export const WEB_BASE_URL = `http://localhost:${WEB_PORT}`;
export const API_BASE_URL = `${apiBaseUrl()}/api/v1`;

/**
 * The scripted chat test only runs against the deterministic sim stack
 * (`mise dev --sim`), where the LLM is replaced by a directive-parsing stub.
 * Set `E2E_SIM=1` to enable it; otherwise it is skipped with a clear reason.
 */
export const SIM_ENABLED = ["1", "true", "yes"].includes(
  (process.env.E2E_SIM ?? "").toLowerCase(),
);

// ---------------------------------------------------------------------------
// Driving and observing a conversation the way a user sees it
// ---------------------------------------------------------------------------

export const COMPOSER_PLACEHOLDER = "What can I do for you today?";

/** The start of the server's line under a reply the model broke (REPLY_FAILURE_LINE[MODEL_ERROR]). */
export const MODEL_ERROR_LINE = /couldn't finish that reply/;

function composer(view: View) {
  return view.screen.getByPlaceholder(COMPOSER_PLACEHOLDER, { exact: false });
}

/** Type a message into the composer and send it. */
export async function sendMessage(view: View, text: string): Promise<void> {
  const box = composer(view);
  await box.fill(text);
  await box.press("Enter");
}

/** The "GAIA is thinking..." row under the conversation, with its tool prefix. */
export function loadingRow(view: View) {
  return view.screen.getByTestId("chat-loading-row");
}

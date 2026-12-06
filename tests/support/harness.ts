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
import {
  type ConversationSample,
  firstShownAt,
  loadingGaps,
  longestBlindWorkMs,
} from "@gaia/shared/conversation";
import { apiBaseUrl } from "./flows/api";

export type { ConversationSample };
export { firstShownAt, loadingGaps, longestBlindWorkMs };

/** The three fixtures every screen flow drives: the active tab is whichever tab is active in `browser`. */
export interface View {
  readonly app: WebApp;
  readonly screen: Screen;
  readonly browser: Browser;
}

const WEB_PORT = process.env.WEB_PORT ?? "3000";

/**
 * The seeded dev user — `DEV_USER`, defined once in `mise.toml` [env] and shared
 * with `mise seed` / `mise dev --sim`. Ports are per-worktree but Mongo is
 * shared, so two worktrees running e2e against the same `DEV_USER` clobber each
 * other's data — run one worktree at a time, or export a distinct `DEV_USER` for
 * both this suite and that worktree's API.
 */
export function devUser(): string {
  const email = process.env.DEV_USER;
  if (!email) {
    throw new Error(
      "DEV_USER is unset — it is defined in mise.toml [env]; run the suite through mise (`mise e2e:agentic`)",
    );
  }
  return email;
}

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

/** How often {@link watchConversation} samples the page. */
const SAMPLE_INTERVAL_MS = 100;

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

export interface ConversationWatch {
  /** Epoch ms the samples' `t` counts from. */
  startedAt: number;
  /** Stop sampling and return every sample; rethrows if a reading failed. */
  stop: () => Promise<ConversationSample[]>;
}

/**
 * Sample the loading row, the conversation's size and which of `lines` it shows every
 * {@link SAMPLE_INTERVAL_MS} until stopped, so a window can start and end at the reading
 * a line first showed in, not when a later poll noticed it. The sampler runs in the
 * page so its cadence does not depend on runner round-trips.
 */
export async function watchConversation(
  view: View,
  lines: readonly string[] = [],
): Promise<ConversationWatch> {
  const startedAt = Date.now();
  await view.browser.evaluate(
    `(${startSampling.toString()})(${JSON.stringify([...lines])}, ${SAMPLE_INTERVAL_MS})`,
  );
  return {
    startedAt,
    stop: () =>
      view.browser.evaluate<ConversationSample[]>(
        () =>
          window.__e2eStopConversationWatch?.() ??
          window.__e2eConversationSamples ??
          [],
      ),
  };
}

declare global {
  interface Window {
    __e2eConversationSamples?: ConversationSample[];
    __e2eStopConversationWatch?: () => ConversationSample[];
  }
}

function startSampling(watched: string[], intervalMs: number): void {
  const samples: ConversationSample[] = [];
  window.__e2eConversationSamples = samples;
  const started = performance.now();
  const read = () => {
    const row = document.querySelector('[data-testid="chat-loading-row"]');
    const content = document.querySelector<HTMLElement>(
      '[data-slot="message-scroller-content"]',
    );
    const onScreen = new Set(
      // biome-ignore lint/performance/useDomNodeTextContent: the e2e reads the text as rendered (block line breaks, CSS-hidden text excluded), which textContent does not give
      (content?.innerText ?? "").split("\n").map((line) => line.trim()),
    );
    samples.push({
      t: Math.round(performance.now() - started),
      loading: row ? (row.textContent ?? "").trim() : null,
      contentLength: content?.textContent?.length ?? 0,
      shown: watched.filter((line) => onScreen.has(line)),
    });
  };
  read();
  const timer = setInterval(read, intervalMs);
  window.__e2eStopConversationWatch = () => {
    clearInterval(timer);
    return samples;
  };
}

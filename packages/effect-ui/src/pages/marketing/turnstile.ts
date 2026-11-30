import { loadScript } from "../../services/loadScript";

/**
 * Cloudflare Turnstile's explicit-render widget, with the options
 * `@marsidev/react-turnstile` gets from
 * `apps/web/src/features/contact/components/ContactForm.tsx`.
 *
 * The React form holds a `TurnstileInstance`; this page holds Cloudflare's own
 * global. The token is read at submit time (a token is single-use, so it is
 * fetched fresh by every attempt) and the widget is reset after each submit,
 * as React's `afterSubmit` does.
 */

const SCRIPT_URL =
  "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";

/** How long a submit waits for a challenge still being solved. */
const TOKEN_TIMEOUT_MS = 15_000;

const TOKEN_POLL_MS = 250;

interface TurnstileOptions {
  readonly sitekey: string;
  readonly theme: "dark";
  readonly appearance: "interaction-only";
}

interface TurnstileApi {
  readonly render: (element: HTMLElement, options: TurnstileOptions) => string;
  readonly getResponse: (widgetId?: string) => string | undefined;
  readonly reset: (widgetId?: string) => void;
}

const turnstile = (): TurnstileApi | undefined =>
  (globalThis as { turnstile?: TurnstileApi }).turnstile;

/** Renders the widget into `element`; the same zero-height box React paints. */
export const renderTurnstile = async (
  element: HTMLElement,
  siteKey: string,
): Promise<void> => {
  await loadScript(SCRIPT_URL);
  const api = turnstile();
  if (api === undefined) {
    throw new Error("The Turnstile script did not install its API");
  }
  api.render(element, {
    sitekey: siteKey,
    theme: "dark",
    appearance: "interaction-only",
  });
};

const sleep = (ms: number) =>
  new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * The widget's token, waiting out a challenge that is still solving. Throws
 * when the widget never produced one, which the form reports as React's
 * "could not verify" message instead of posting without proof.
 */
export const turnstileToken = async (
  timeoutMs = TOKEN_TIMEOUT_MS,
): Promise<string> => {
  const api = turnstile();
  if (api === undefined) {
    throw new Error("Turnstile is not mounted");
  }

  const started = Date.now();
  for (;;) {
    const token = api.getResponse();
    if (typeof token === "string" && token !== "") return token;
    if (Date.now() - started >= timeoutMs) {
      throw new Error("Turnstile did not produce a token");
    }
    await sleep(TOKEN_POLL_MS);
  }
};

/** A token is single-use, so every submit clears the widget for the next one. */
export const resetTurnstile = (): void => {
  turnstile()?.reset();
};

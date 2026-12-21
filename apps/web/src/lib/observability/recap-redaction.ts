// A recap link's code is its only secret: whoever has the URL sees the run's
// screenshots. PostHog records page URLs on every event and inside replay
// snapshots, so the code is replaced with a placeholder before anything is sent.

import type { BeforeSendFn, CaptureResult } from "posthog-js";

const RECAP_PATH = /(\/recap\/)[^/?#\s"'\\]+/g;
const RECAP_MARKER = "/recap/";
const REDACTED_CODE = "redacted";

/** The event properties PostHog fills with the page's URL, or a URL the visit began on. */
const URL_PROPERTIES = [
  "$current_url",
  "$pathname",
  "$initial_current_url",
  "$initial_pathname",
  "$session_entry_url",
  "$session_entry_pathname",
  "$referrer",
  "$initial_referrer",
] as const;

const redactText = (text: string): string =>
  text.replace(RECAP_PATH, `$1${REDACTED_CODE}`);

/** Walk a payload, redacting every string and rebuilding only what changed hands. */
function redactDeep(value: unknown): unknown {
  if (typeof value === "string") return redactText(value);
  if (Array.isArray(value)) return value.map(redactDeep);
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, inner]) => [key, redactDeep(inner)]),
    );
  }
  return value;
}

const touchesRecap = (properties: CaptureResult["properties"]): boolean =>
  URL_PROPERTIES.some((name) => {
    const url = properties[name];
    return typeof url === "string" && url.includes(RECAP_MARKER);
  });

/**
 * PostHog `before_send` hook: an event from a visit that touched a recap page
 * has the code removed from its URL properties and, for session replay, from
 * the page hrefs inside the snapshot. Every other event passes untouched.
 */
export const redactRecapCode: BeforeSendFn = (
  result: CaptureResult | null,
): CaptureResult | null => {
  if (!result || !touchesRecap(result.properties)) return result;
  return {
    ...result,
    properties: redactDeep(result.properties) as CaptureResult["properties"],
  };
};

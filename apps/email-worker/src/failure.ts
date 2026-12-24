import { FIRST_RETRY_MS, MAX_RETRY_MS } from "./timing";

/** Cloudflare's codes for "not sent, and a later try may pass". Anything else stops: a blind retry could mail twice. */
const TRY_LATER_CODES: ReadonlySet<string> = new Set([
  "E_RATE_LIMIT_EXCEEDED",
  "E_DAILY_LIMIT_EXCEEDED",
  "E_EMAIL_SENDING_NOT_READY",
  "E_INTERNAL_SERVER_ERROR",
]);
const SUPPRESSED_CODE = "E_RECIPIENT_SUPPRESSED";
const UNKNOWN_CODE = "unknown";
const EMAIL_ADDRESS = /[^\s<>"']+@[^\s<>"']+/g;

/** With the delays below, just over 24 hours: long enough for a spent daily limit to reset. */
export const RETRY_LIMIT = 31;

export type Failure = {
  outcome: "try-later" | "suppressed" | "failed";
  /** Cloudflare's error code. */
  code: string;
  /** Cloudflare's words, with any address taken out. */
  detail: string;
};

function codeOf(error: Error): string {
  const code = "code" in error ? String(error.code) : "";
  return code.startsWith("E_") ? code : UNKNOWN_CODE;
}

/** Cloudflare's own error, out of the ones the SDK wraps it in. */
function providerError(error: unknown): Error {
  let current = error instanceof Error ? error : new Error(String(error));
  while (codeOf(current) === UNKNOWN_CODE && current.cause instanceof Error)
    current = current.cause;
  return current;
}

function outcomeOf(code: string): Failure["outcome"] {
  if (TRY_LATER_CODES.has(code)) return "try-later";
  return code === SUPPRESSED_CODE ? "suppressed" : "failed";
}

export function classifyFailure(error: unknown): Failure {
  const refusal = providerError(error);
  const code = codeOf(refusal);
  const detail = refusal.message.replaceAll(EMAIL_ADDRESS, "[address]");
  return { outcome: outcomeOf(code), code, detail };
}

/** Doubles from 30 seconds to an hour. */
export function retryDelayMs(attempt: number): number {
  return Math.min(FIRST_RETRY_MS * 2 ** (attempt - 1), MAX_RETRY_MS);
}

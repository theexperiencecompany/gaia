import type { ErrorEnvelope } from "../api/generated";

export const OFFLINE = "I can’t reach GAIA. Check your internet and try again.";
const BROKEN = "Something went wrong on my side. Try again, or use Google.";
const ODD_EMAIL = "That email doesn’t look right.";
const TOO_MANY = "Too many tries. Wait a while, or use Google.";

/** What to tell the person. The API's own words are only used where it wrote them for people. */
export function explainRefusal(
  status: number,
  envelope: ErrorEnvelope | undefined,
): string {
  if (status === 422) return ODD_EMAIL;
  if (envelope?.code?.startsWith("email_code_")) return envelope.message;
  return status === 429 ? TOO_MANY : BROKEN;
}

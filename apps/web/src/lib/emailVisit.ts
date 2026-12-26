import type { EventProperties } from "@gaia/shared/analytics/events";

/** The email whose link opened this tab, as the API tags its links. */
type EmailVisit = EventProperties["platform_email:visited"];

const STORAGE_KEY = "gaia:email-visit";
const COUNTED_KEY = "gaia:email-visit:counted:";
const STEP = /^[a-z0-9_]{1,64}$/;

const EMAIL_KINDS = {
  welcome: true,
  getting_started: true,
  win_back: true,
  badge: true,
  brief: true,
  notification: true,
  billing: true,
  support: true,
  account: true,
  news: true,
} satisfies Record<EmailVisit["kind"], true>;

function isEmailKind(value: string | null): value is EmailVisit["kind"] {
  return value !== null && Object.hasOwn(EMAIL_KINDS, value);
}

function readTags(search: string): EmailVisit | null {
  const params = new URLSearchParams(search);
  const kind = params.get("utm_campaign");
  if (params.get("utm_medium") !== "email" || !isEmailKind(kind)) return null;
  const step = params.get("utm_content");
  return step && STEP.test(step) ? { kind, step } : { kind };
}

/** Keep the email this page was opened from until it is counted, through a sign-in on another site. */
export function rememberEmailVisit(search: string): void {
  const visit = readTags(search);
  if (!visit) return;
  try {
    const kept = JSON.stringify(visit);
    // A reload, or Back to the tagged page, is the same visit.
    if (sessionStorage.getItem(COUNTED_KEY + kept) !== null) return;
    sessionStorage.setItem(STORAGE_KEY, kept);
  } catch {
    // Storage can be blocked; the visit then goes uncounted.
  }
}

/** Hand over the remembered visit to count, once. */
export function takeEmailVisit(): EmailVisit | null {
  try {
    const kept = sessionStorage.getItem(STORAGE_KEY);
    if (!kept) return null;
    sessionStorage.removeItem(STORAGE_KEY);
    sessionStorage.setItem(COUNTED_KEY + kept, "");
    return JSON.parse(kept) as EmailVisit;
  } catch {
    return null;
  }
}

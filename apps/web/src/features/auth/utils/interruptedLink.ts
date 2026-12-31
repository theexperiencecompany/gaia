import { CONSENT_PATH } from "@/features/connected-apps/constants";

const INTERRUPTED_LINK_KEY = "gaia_interrupted_link";
/** The links themselves live ten minutes, so one kept longer would only open as expired. */
const INTERRUPTED_LINK_TTL_MS = 9 * 60 * 1000;

const LINK_PATHS = [
  "/auth/link-platform",
  CONSENT_PATH,
  "/settings/devices/approve",
];

interface InterruptedLink {
  href: string;
  at: number;
}

function isInterruptedLink(value: unknown): value is InterruptedLink {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as { href?: unknown }).href === "string" &&
    typeof (value as { at?: unknown }).at === "number"
  );
}

/** Whether somebody was sent here to do one thing, rather than walking around the app. */
const asksForSomething = (pathname: string, query: URLSearchParams): boolean =>
  LINK_PATHS.includes(pathname) ||
  (pathname === "/integrations" && query.has("connect"));

/** Keep the link a new person followed, when onboarding has to come first. */
export function keepInterruptedLink(pathname: string): void {
  if (typeof window === "undefined") return;
  const { search } = window.location;
  if (!asksForSomething(pathname, new URLSearchParams(search))) return;
  const link: InterruptedLink = { href: pathname + search, at: Date.now() };
  sessionStorage.setItem(INTERRUPTED_LINK_KEY, JSON.stringify(link));
}

/** The link to go back to, or null when there is none or it has gone stale. */
export function readInterruptedLink(): string | null {
  if (typeof window === "undefined") return null;
  const raw = sessionStorage.getItem(INTERRUPTED_LINK_KEY);
  if (!raw) return null;
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!isInterruptedLink(parsed)) return null;
  return Date.now() - parsed.at < INTERRUPTED_LINK_TTL_MS ? parsed.href : null;
}

export function clearInterruptedLink(): void {
  if (typeof window !== "undefined")
    sessionStorage.removeItem(INTERRUPTED_LINK_KEY);
}

import type {
  ConnectedAppAccess,
  ConsentPromptResponse,
} from "@shared/api/generated";

export function allowsFor(
  prompt: ConsentPromptResponse,
  access: ConnectedAppAccess,
): string[] {
  return (
    prompt.access_levels.find((level) => level.access === access)?.allows ?? []
  );
}

/** URL schemes that run code in this page instead of leaving it. */
const SCRIPT_PROTOCOLS = new Set([
  "javascript:",
  "data:",
  "vbscript:",
  "blob:",
]);

export class UnsafeRedirectError extends Error {}

/** The app's redirect, refused when it would run code on GAIA instead of returning to the app. */
export function safeRedirect(redirectUrl: string): string {
  if (SCRIPT_PROTOCOLS.has(new URL(redirectUrl).protocol)) {
    throw new UnsafeRedirectError(redirectUrl);
  }
  return redirectUrl;
}

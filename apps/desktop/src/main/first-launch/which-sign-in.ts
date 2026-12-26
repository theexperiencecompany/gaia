/**
 * What a signed-out person is shown.
 *
 * @module first-launch/which-sign-in
 */

import type { DesktopSettings } from "@gaia/shared/desktop-tools";

/** GAIA's opening over the whole screen, or the same sign-in in an ordinary window. */
export type SignInKind = "opening" | "window";

export interface LaunchFacts {
  platform: NodeJS.Platform;
  settings: Pick<DesktopSettings, "firstLaunchSeen" | "selfHostOrigin">;
  /** A link this launch was started with, such as a finished browser sign-in. */
  hasPendingLink: boolean;
  hasSession: () => Promise<boolean>;
}

/** Null opens the web app: somebody signed in, or a server with its own sign-in page. */
export async function whichSignIn({
  platform,
  settings,
  hasPendingLink,
  hasSession,
}: LaunchFacts): Promise<SignInKind | null> {
  if (settings.selfHostOrigin || hasPendingLink) return null;
  if (await hasSession()) return null;
  return platform === "darwin" && !settings.firstLaunchSeen
    ? "opening"
    : "window";
}

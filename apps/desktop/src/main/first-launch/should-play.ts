/**
 * When GAIA's opening plays instead of the app's window.
 *
 * @module first-launch/should-play
 */

import type { DesktopSettings } from "@gaia/shared/desktop-tools";

export interface LaunchFacts {
  platform: NodeJS.Platform;
  settings: Pick<DesktopSettings, "firstLaunchSeen" | "selfHostOrigin">;
  /** A link this launch was started with, such as a finished browser sign-in. */
  hasPendingLink: boolean;
  hasSession: () => Promise<boolean>;
}

/**
 * Once per Mac, for somebody who is signed out of GAIA Cloud. The cookie is asked for last:
 * every later launch is decided without waiting for it.
 */
export async function shouldPlayFirstLaunch({
  platform,
  settings,
  hasPendingLink,
  hasSession,
}: LaunchFacts): Promise<boolean> {
  if (platform !== "darwin") return false;
  if (settings.firstLaunchSeen || settings.selfHostOrigin) return false;
  if (hasPendingLink) return false;
  return !(await hasSession());
}

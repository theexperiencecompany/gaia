/** GAIA's opening plays once, on a Mac, for somebody who is signed out. */

import { describe, expect, it, vi } from "vitest";
import {
  type LaunchFacts,
  shouldPlayFirstLaunch,
} from "../src/main/first-launch/should-play";

const FIRST_LAUNCH: LaunchFacts = {
  platform: "darwin",
  settings: { firstLaunchSeen: false, selfHostOrigin: null },
  hasPendingLink: false,
  hasSession: async () => false,
};

describe("shouldPlayFirstLaunch", () => {
  it("plays on a Mac's first signed-out launch", async () => {
    expect(await shouldPlayFirstLaunch(FIRST_LAUNCH)).toBe(true);
  });

  it.each<[string, Partial<LaunchFacts>]>([
    ["on Windows", { platform: "win32" }],
    ["on Linux", { platform: "linux" }],
    [
      "a second time",
      { settings: { firstLaunchSeen: true, selfHostOrigin: null } },
    ],
    [
      "on a self-hosted server",
      {
        settings: {
          firstLaunchSeen: false,
          selfHostOrigin: "https://gaia.example.com",
        },
      },
    ],
    ["over a link the app was opened with", { hasPendingLink: true }],
    ["for somebody already signed in", { hasSession: async () => true }],
  ])("does not play %s", async (_when, facts) => {
    expect(await shouldPlayFirstLaunch({ ...FIRST_LAUNCH, ...facts })).toBe(
      false,
    );
  });

  it("does not make later launches wait for the cookie", async () => {
    const hasSession = vi.fn(async () => false);
    await shouldPlayFirstLaunch({
      ...FIRST_LAUNCH,
      settings: { firstLaunchSeen: true, selfHostOrigin: null },
      hasSession,
    });
    expect(hasSession).not.toHaveBeenCalled();
  });
});

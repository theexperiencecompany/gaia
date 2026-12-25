/** GAIA's opening plays once, on a Mac. After it, signed-out people get the same page in a window. */

import { describe, expect, it } from "vitest";
import {
  type LaunchFacts,
  whichSignIn,
} from "../src/main/first-launch/which-sign-in";

const FIRST_LAUNCH: LaunchFacts = {
  platform: "darwin",
  settings: { firstLaunchSeen: false, selfHostOrigin: null },
  hasPendingLink: false,
  hasSession: async () => false,
};

describe("whichSignIn", () => {
  it("plays the opening on a Mac's first signed-out launch", async () => {
    expect(await whichSignIn(FIRST_LAUNCH)).toBe("opening");
  });

  it.each<[string, Partial<LaunchFacts>]>([
    ["on Windows", { platform: "win32" }],
    ["on Linux", { platform: "linux" }],
    [
      "once the opening has been seen",
      { settings: { firstLaunchSeen: true, selfHostOrigin: null } },
    ],
  ])("shows the plain sign-in window %s", async (_when, facts) => {
    expect(await whichSignIn({ ...FIRST_LAUNCH, ...facts })).toBe("window");
  });

  it.each<[string, Partial<LaunchFacts>]>([
    [
      "a self-hosted server, which has its own sign-in",
      {
        settings: {
          firstLaunchSeen: false,
          selfHostOrigin: "https://gaia.example.com",
        },
      },
    ],
    ["a link the app was opened with", { hasPendingLink: true }],
    ["somebody already signed in", { hasSession: async () => true }],
  ])("opens the web app for %s", async (_whom, facts) => {
    expect(await whichSignIn({ ...FIRST_LAUNCH, ...facts })).toBeNull();
  });
});

import { describe, expect, it } from "vitest";
import { mayReload, type ReloadMoment } from "./mayReload";

/** Someone opened the app and has not touched it: the start screen, nothing written, nothing running. */
const JUST_OPENED: ReloadMoment = {
  appState: "active",
  isUntouched: true,
  isAtStart: true,
  hasOpenChat: false,
  isRestoring: false,
  isSigningIn: false,
  hasUnsavedDraft: false,
  isReplying: false,
  isHeld: false,
};
const LEFT: ReloadMoment = {
  ...JUST_OPENED,
  appState: "background",
  isUntouched: false,
};

describe("when a downloaded version may take over", () => {
  it("takes over an app that was opened and not touched yet", () => {
    expect(mayReload(JUST_OPENED)).toBe(true);
  });

  it("takes over once the person has left, whatever they had touched, chat open or not", () => {
    expect(mayReload(LEFT)).toBe(true);
    expect(mayReload({ ...LEFT, hasOpenChat: true })).toBe(true);
  });

  it("leaves someone alone who has started using the app", () => {
    expect(mayReload({ ...JUST_OPENED, isUntouched: false })).toBe(false);
  });

  it("leaves someone alone who came back to a chat they were reading", () => {
    expect(mayReload({ ...JUST_OPENED, hasOpenChat: true })).toBe(false);
  });

  it("never takes over from any screen but the start, even in the background", () => {
    expect(mayReload({ ...JUST_OPENED, isAtStart: false })).toBe(false);
    expect(mayReload({ ...LEFT, isAtStart: false })).toBe(false);
  });

  it.each([
    "isRestoring",
    "isSigningIn",
    "hasUnsavedDraft",
    "isReplying",
    "isHeld",
  ] as const)("never while %s, in front or behind", (reason) => {
    expect(mayReload({ ...JUST_OPENED, [reason]: true })).toBe(false);
    expect(mayReload({ ...LEFT, [reason]: true })).toBe(false);
  });

  // iOS says inactive under a permission question, Face ID and the app switcher: the person is still here.
  it.each(["inactive", "unknown"])("waits while the app is %s", (appState) => {
    expect(mayReload({ ...JUST_OPENED, appState })).toBe(false);
  });
});

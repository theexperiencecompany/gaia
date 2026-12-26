// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { asksToPaste, toPageKey } from "./pageKeys";

const CTRL = 2;
const SHIFT = 8;

function on(platform: string) {
  vi.spyOn(navigator, "platform", "get").mockReturnValue(platform);
}

function press(key: string, held: KeyboardEventInit = {}, altGraph = false) {
  const event = new KeyboardEvent("keydown", { key, code: key, ...held });
  vi.spyOn(event, "getModifierState").mockReturnValue(altGraph);
  return toPageKey(event);
}

afterEach(() => vi.restoreAllMocks());

describe("a Mac keyboard on GAIA's Linux browser", () => {
  it("sends Cmd shortcuts as the Ctrl ones the page knows", () => {
    on("MacIntel");
    expect(press("a", { metaKey: true })).toMatchObject({
      key: "a",
      modifiers: CTRL,
      text: undefined,
    });
    expect(press("Meta", { metaKey: true }).key).toBe("Control");
  });

  it("goes to the ends of a line and by words the way a Mac does", () => {
    on("MacIntel");
    expect(press("ArrowLeft", { metaKey: true, shiftKey: true })).toMatchObject(
      { key: "Home", keyCode: 36, modifiers: SHIFT },
    );
    expect(press("ArrowDown", { metaKey: true })).toMatchObject({
      key: "End",
      modifiers: CTRL,
    });
    expect(press("Backspace", { altKey: true })).toMatchObject({
      key: "Backspace",
      modifiers: CTRL,
    });
  });

  it("types what Option makes instead of sending an Alt shortcut", () => {
    on("MacIntel");
    expect(press("å", { altKey: true })).toMatchObject({
      text: "å",
      modifiers: 0,
    });
  });
});

describe("other keyboards", () => {
  it("types a character that needs AltGr, which Windows reports as Ctrl and Alt", () => {
    on("Win32");
    expect(press("@", { ctrlKey: true, altKey: true }, true)).toMatchObject({
      text: "@",
      modifiers: 0,
    });
  });

  it("types plain characters and Enter, and leaves a Ctrl shortcut as one", () => {
    on("Win32");
    expect(press("a").text).toBe("a");
    expect(press("Enter").text).toBe("\r");
    expect(press("a", { ctrlKey: true })).toMatchObject({
      modifiers: CTRL,
      text: undefined,
    });
  });
});

describe("asking to paste", () => {
  it.each([
    ["MacIntel", { metaKey: true }, true],
    ["MacIntel", { ctrlKey: true }, false],
    ["Win32", { ctrlKey: true }, true],
    ["Win32", {}, false],
  ])("on %s with %o is %s", (platform, held, asks) => {
    on(platform);
    const v = new KeyboardEvent("keydown", { key: "v", keyCode: 86, ...held });
    expect(asksToPaste(v)).toBe(asks);
  });
});

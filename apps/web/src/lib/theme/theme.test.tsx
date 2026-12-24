// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { THEME_BOOT_SCRIPT, THEME_STORAGE_KEY } from "./bootScript";
import {
  setThemePreference,
  useTheme,
  useThemePreference,
  useThemeSync,
} from "./theme";

const root = document.documentElement;
const boot = () => new Function(THEME_BOOT_SCRIPT)();

/** The operating system's light or dark setting. */
const device = Object.assign(new EventTarget(), { matches: false });
const setDevice = (theme: "light" | "dark") => {
  device.matches = theme === "light";
  device.dispatchEvent(new Event("change"));
};
const reload = () => {
  root.className = "font dark";
  boot();
};

describe("the page theme", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", (query: string) => {
      expect(query).toBe("(prefers-color-scheme: light)");
      return device;
    });
    localStorage.clear();
    device.matches = false;
    root.className = "font dark";
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it.each(["light", "dark"] as const)(
    "a first visit from a %s device opens in that theme, before the page paints",
    (theme) => {
      setDevice(theme);
      reload();
      expect(root.className).toBe(`font ${theme}`);
    },
  );

  it.each([
    ["light", "dark"],
    ["dark", "light"],
  ] as const)("a %s choice beats a %s device", (choice, other) => {
    setDevice(other);
    setThemePreference(choice);
    expect(root.className).toBe(`font ${choice}`);
    reload();
    expect(root.className).toBe(`font ${choice}`);
  });

  it("going back to System follows the device again", () => {
    setDevice("light");
    setThemePreference("dark");
    setThemePreference("system");
    expect(root.className).toBe("font light");
    reload();
    expect(root.className).toBe("font light");
  });

  it("follows the device while the page is open, unless a theme is chosen", () => {
    const { unmount } = renderHook(() => useThemeSync());
    act(() => setDevice("light"));
    expect(root.className).toBe("font light");
    act(() => setThemePreference("dark"));
    act(() => setDevice("light"));
    expect(root.className).toBe("font dark");
    unmount();
  });

  it("follows a choice made in another tab", () => {
    const { result, unmount } = renderHook(() => {
      useThemeSync();
      return useThemePreference();
    });
    expect(result.current).toBe("system");
    act(() => {
      localStorage.setItem(THEME_STORAGE_KEY, "light");
      window.dispatchEvent(new Event("storage"));
    });
    expect(root.className).toBe("font light");
    expect(result.current).toBe("light");
    unmount();
  });

  it("works for the visit when the browser blocks storage", () => {
    const blocked = () => {
      throw new Error("blocked");
    };
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(blocked);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(blocked);
    setDevice("light");
    reload();
    expect(root.className).toBe("font light");
    setThemePreference("dark");
    expect(root.className).toBe("font dark");
    const { result } = renderHook(() => useThemePreference());
    expect(result.current).toBe("dark");
  });

  it("puts light back when React rebuilds the document as dark", () => {
    setThemePreference("light");
    root.className = "font dark";
    const { unmount } = renderHook(() => useThemeSync());
    expect(root.className).toBe("font light");
    unmount();
  });

  it("tells canvases and maps when the theme changes", async () => {
    const { result } = renderHook(() => useTheme());
    expect(result.current).toBe("dark");
    await act(async () => setThemePreference("light"));
    expect(result.current).toBe("light");
  });
});

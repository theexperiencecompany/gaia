// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { THEME_BOOT_SCRIPT, THEME_STORAGE_KEY } from "./bootScript";
import { setTheme, useStoredTheme, useTheme } from "./theme";

const root = document.documentElement;
const boot = () => new Function(THEME_BOOT_SCRIPT)();

describe("the page theme", () => {
  beforeEach(() => {
    localStorage.clear();
    root.className = "font dark";
  });

  it("stays dark until someone turns light on", () => {
    boot();
    expect(root.className).toBe("font dark");
  });

  it("comes back light before the page paints, keeping the font classes", () => {
    setTheme("light");
    root.className = "font dark";
    boot();
    expect(root.className).toBe("font light");
  });

  it("goes back to dark on the next load once light is switched off", () => {
    setTheme("light");
    setTheme("dark");
    root.className = "font dark";
    boot();
    expect(root.className).toBe("font dark");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("dark");
  });

  it("works for the visit when the browser blocks storage", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    expect(boot).not.toThrow();
    expect(() => renderHook(() => useStoredTheme())).not.toThrow();
    expect(root.className).toBe("font dark");
    setTheme("light");
    expect(root.className).toBe("font light");
    vi.restoreAllMocks();
  });

  it("puts light back when React rebuilds the document as dark", () => {
    setTheme("light");
    root.className = "font dark";
    renderHook(() => useStoredTheme());
    expect(root.className).toBe("font light");
  });

  it("tells canvases and maps when the theme changes", async () => {
    const { result } = renderHook(() => useTheme());
    expect(result.current).toBe("dark");
    await act(async () => setTheme("light"));
    expect(result.current).toBe("light");
  });
});

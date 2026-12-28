import { afterEach, describe, expect, it, vi } from "vitest";
import { openUrl } from "@/lib/open-url";
import { toast } from "@/lib/toast";

vi.mock("@/lib/toast", () => ({ toast: { error: vi.fn() } }));

/** A page whose location records where it was sent. */
function stubWindow() {
  const open = vi.fn();
  const location = { href: "https://heygaia.io/c" };
  vi.stubGlobal("window", { open, location });
  return { open, location };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe("openUrl", () => {
  it.each([
    "javascript:alert(1)",
    " JavaScript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "//evil.example",
  ])("never opens %s, in a new tab or this one", (url) => {
    const { open, location } = stubWindow();
    openUrl(url, { newTab: true });
    openUrl(url, { newTab: false });
    expect(open).not.toHaveBeenCalled();
    expect(location.href).toBe("https://heygaia.io/c");
    expect(toast.error).toHaveBeenCalledTimes(2);
  });

  it("opens a web address where it was asked to", () => {
    const { open, location } = stubWindow();
    openUrl("https://example.com/a", { newTab: true });
    expect(open).toHaveBeenCalledWith(
      "https://example.com/a",
      "_blank",
      "noopener,noreferrer",
    );
    expect(location.href).toBe("https://heygaia.io/c");
    openUrl("/todos", { newTab: false });
    expect(location.href).toBe("/todos");
    expect(open).toHaveBeenCalledTimes(1);
    expect(toast.error).not.toHaveBeenCalled();
  });
});

import { describe, expect, it } from "vitest";
import { faviconUrl } from "./favicon";

describe("faviconUrl", () => {
  it("names the host and size", () => {
    expect(faviconUrl("github.com", 64)).toBe(
      "https://www.google.com/s2/favicons?domain=github.com&sz=64",
    );
  });

  it("encodes a host that carries query characters", () => {
    expect(faviconUrl("a.com&sz=1", 64)).toBe(
      "https://www.google.com/s2/favicons?domain=a.com%26sz%3D1&sz=64",
    );
  });
});

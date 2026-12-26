import { describe, expect, it } from "vitest";

import { showsMarketingChrome } from "@/components/layouts/marketingChrome";

describe("marketing chrome", () => {
  it.each(["/login", "/login/return", "/signup", "/desktop-login"])(
    "is hidden on %s, which is a page of its own",
    (pathname) => {
      expect(showsMarketingChrome(pathname)).toBe(false);
    },
  );

  it.each(["/pricing", "/"])("stays on %s", (pathname) => {
    expect(showsMarketingChrome(pathname)).toBe(true);
  });
});

import { describe, expect, it } from "vitest";

import { showsMarketingChrome } from "@/components/layouts/marketingChrome";

describe("marketing chrome around the auth pages", () => {
  it.each(["/login", "/signup"])(
    "is hidden on a self-hosted instance's %s",
    (pathname) => {
      expect(showsMarketingChrome(pathname, true)).toBe(false);
    },
  );

  it.each(["/signup", "/pricing", "/"])(
    "stays on hosted GAIA's %s",
    (pathname) => {
      expect(showsMarketingChrome(pathname, false)).toBe(true);
    },
  );

  it.each(["/login", "/desktop-login"])(
    "is always hidden on %s, whose card is the whole page",
    (pathname) => {
      expect(showsMarketingChrome(pathname, false)).toBe(false);
    },
  );
});

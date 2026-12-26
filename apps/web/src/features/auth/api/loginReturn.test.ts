import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";
import { withLoginReturn } from "./loginReturn";

const visit = (path: string) => {
  const { pathname, search } = withLoginReturn(
    new NextRequest(`https://heygaia.io${path}`, {
      headers: { host: "heygaia.io" },
    }),
  ).nextUrl;
  return pathname + search;
};

describe("withLoginReturn", () => {
  it.each(["/login?return_url=%2Fconnect%2Fabc", "/login?error=invalid_state"])(
    "gives %s the page that reads it",
    (path) => {
      expect(visit(path)).toBe(path.replace("/login", "/login/return"));
    },
  );

  // These are served saved, one copy for everybody.
  it.each(["/login", "/login?utm_source=x", "/pricing?return_url=%2Fc"])(
    "leaves %s alone",
    (path) => {
      expect(visit(path)).toBe(path);
    },
  );
});

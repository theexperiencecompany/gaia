import { beforeEach, describe, expect, it, vi } from "vitest";

const { signIn } = vi.hoisted(() => ({ signIn: vi.fn() }));
vi.mock("expo", () => ({ requireOptionalNativeModule: () => ({ signIn }) }));

import { signInToSite } from "./index";

const cookie = (domain: string) => ({
  name: "sid",
  value: "v",
  domain,
  path: "/",
  expires: -1,
  httpOnly: true,
  secure: true,
  sameSite: "Lax" as const,
});
const page = (...domains: string[]) => ({
  url: "https://www.shop.com/",
  origin: "https://www.shop.com",
  cookies: domains.map(cookie),
  localStorage: '[["token","1"]]',
});

describe("what a sign-in on the phone hands over", () => {
  beforeEach(() => signIn.mockReset());

  it("is the asked-for sites' own cookies, never the account's used on the way", async () => {
    signIn.mockResolvedValue(
      page(
        ".shop.com",
        "auth.shop.com",
        "SHOP.com",
        ".google.com",
        "notshop.com",
        "shop.com.evil.net",
      ),
    );

    const login = await signInToSite("https://www.shop.com/login", [
      "shop.com",
    ]);

    expect(login?.cookies.map(({ domain }) => domain)).toEqual([
      ".shop.com",
      "auth.shop.com",
      "SHOP.com",
    ]);
    expect(login?.origins).toEqual([
      {
        origin: "https://www.shop.com",
        localStorage: [{ name: "token", value: "1" }],
      },
    ]);
  });

  it("is nothing when the user closed the sheet", async () => {
    signIn.mockResolvedValue(null);

    expect(await signInToSite("https://shop.com", ["shop.com"])).toBeNull();
  });
});

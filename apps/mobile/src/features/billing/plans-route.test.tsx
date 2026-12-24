import { render } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import PlansRoute from "@/app/plans";
import { useSessionStore } from "@/lib/session";

let params: Record<string, string>;
vi.mock("expo-router", () => ({
  Redirect: ({ href }: { href: string }) => `goes to ${href}`,
  useLocalSearchParams: () => params,
  useRouter: () => ({ back: () => undefined }),
}));
vi.mock("./PlanOffer", () => ({ PlanOffer: () => "the offer" }));

beforeEach(() => {
  params = { source: "mobile_settings" };
  useSessionStore.getState().setSignedOut();
});

// "Bought on another account" signs out from the offer itself, which used to stay over the sign-in screen.
it("leaves for the sign-in screen when the person signs out from the offer", () => {
  expect(render(<PlansRoute />).container.textContent).toBe("goes to /login");
});

// Opened from a link, the offer had no source and GAIA refused every tap on Subscribe.
it.each([
  [{ source: "mobile_limit_card" }, "the offer"],
  [{}, "goes to /settings/plan"],
  [{ source: "somewhere" }, "goes to /settings/plan"],
])(
  "opens only for a place in the app that asked for it: %o",
  (asked, shown) => {
    params = asked;
    useSessionStore.getState().setSession({
      origin: "https://api.test",
      token: "gmd_ada",
      user: { id: "ada", email: "ada@example.test", name: "Ada" },
    });
    expect(render(<PlansRoute />).container.textContent).toBe(shown);
  },
);

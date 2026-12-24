import { render } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import PlansRoute from "@/app/plans";
import { useSessionStore } from "@/lib/session";

vi.mock("expo-router", () => ({
  Redirect: ({ href }: { href: string }) => `goes to ${href}`,
  useLocalSearchParams: () => ({ source: "mobile_settings" }),
  useRouter: () => ({ back: () => undefined }),
}));
vi.mock("./PlanOffer", () => ({ PlanOffer: () => "the offer" }));

beforeEach(() => {
  useSessionStore.getState().setSignedOut();
});

// "Bought on another account" signs out from the offer itself, which used to stay over the sign-in screen.
it("leaves for the sign-in screen when the person signs out from the offer", () => {
  expect(render(<PlansRoute />).container.textContent).toBe("goes to /login");
});

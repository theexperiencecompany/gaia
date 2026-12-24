import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import PlanStates from "@/app/dev/plans";

const real = vi.hoisted(() => ({ post: vi.fn(), buy: vi.fn() }));
let state = "";
vi.mock("expo-router", () => ({
  Redirect: () => null,
  useLocalSearchParams: () => ({ state }),
  useRouter: () => ({ back: () => undefined }),
}));
vi.mock("@/components/safe-area-view", () => ({ SafeAreaView: () => null }));
vi.mock("sonner-native", () => ({ toast: {} }));
vi.mock("@/app/settings/plan", () => ({ default: () => null }));
vi.mock("@/features/auth/confirm-sign-out", () => ({
  confirmSignOut: () => undefined,
}));
vi.mock("../store", () => ({
  HAS_STORE: true,
  store: { buy: real.buy, unfinished: real.buy, owned: real.buy },
}));
vi.mock("../OfferSheet", () => ({
  TITLE_GROWTH: 1,
  OfferSheet: ({ children, footer }: Record<string, unknown>) => [
    children,
    footer,
  ],
}));
vi.mock("@/lib/api", async (actual) => ({
  ...(await actual<object>()),
  api: { post: real.post, get: real.post },
}));

// The buttons of a made-up plan reached the real store and the real account.
it.each([
  ["offer", /^Subscribe for/],
  ["unconfirmed", "Try again"],
])("buys nothing from the preview %s", async (name, button) => {
  state = name;
  render(<PlanStates />);
  fireEvent.click(await screen.findByText(button));
  await waitFor(() => expect(screen.getByText(button)).toBeTruthy());
  expect(real.post).not.toHaveBeenCalled();
  expect(real.buy).not.toHaveBeenCalled();
});

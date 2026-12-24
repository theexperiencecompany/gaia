import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { useRoute } from "../router";
import { ORIGIN } from "./gaia";

vi.stubEnv("EXPO_PUBLIC_TEST_SERVER_URL", ORIGIN);
const { default: Index } = await import("@/app/index");
const { default: OnboardingRoute } = await import("@/app/onboarding");
const { ActionSheetHost } = await import("@/components/card-kit/show-actions");
const { signInAsTestPerson } = await import("@/features/test-people/people");
const { queryClient } = await import("@/lib/query-client");

const SOON = { timeout: 15_000 };

function App() {
  const path = useRoute((state) => state.path);
  return (
    <QueryClientProvider client={queryClient}>
      {path === "/onboarding" ? <OnboardingRoute /> : null}
      {path === "/" ? <Index /> : null}
      <ActionSheetHost />
    </QueryClientProvider>
  );
}

async function tap(element: Promise<HTMLElement>) {
  const target = await element;
  await act(async () => {
    fireEvent.click(target);
  });
}
const byId = (testID: string) => screen.findByTestId(testID, undefined, SOON);
const byWords = (words: string) => screen.findByText(words, undefined, SOON);

/** Needs a server with the pretend store: scripts/dev/phone-test-server.sh. */
it("takes a new person from hello, past a failed payment and a lost connection, to their first chat", async () => {
  const said: string[] = [];
  const reach = globalThis.fetch;
  vi.stubGlobal("fetch", async (url: string, request?: RequestInit) => {
    const answer = await reach(url, request);
    if (String(url).includes("/integrations/"))
      said.push(`${String(url).split("/integrations/")[1]} ${answer.status}`);
    return answer;
  });
  await signInAsTestPerson("new", { startOver: true });
  render(<App />);
  await tap(byId("onboarding-hello"));
  await tap(byId("option-founder"));
  await tap(byId("option-inbox"));
  await tap(byId("onboarding-continue"));
  await tap(byId("option-friend"));
  await tap(byId("onboarding-keep-default"));

  expect((await byId("plan-yearly")).textContent).toContain("$339.99");
  await tap(byId("onboarding-buy"));
  await tap(byWords("Declined"));
  await byWords("That payment didn't go through. You haven't been charged.");

  await tap(byId("onboarding-buy"));
  await tap(byWords("Paid, but GAIA unreachable"));
  await byWords("Almost there");
  await tap(byWords("Try again"));

  // GAIA says Pro is on, so the plans are left without another tap, and Gmail is not refused.
  await tap(byId("onboarding-connect-gmail"));
  await waitFor(
    () =>
      expect(said.some((each) => each.startsWith("connect/gmail"))).toBe(true),
    SOON,
  );
  expect(said.filter((each) => each.endsWith(" 402"))).toEqual([]);
  await tap(byId("onboarding-inbox-later"));
  await byId("chat-screen");
  expect(screen.queryByTestId("onboarding-buy")).toBeNull();
}, 60_000);

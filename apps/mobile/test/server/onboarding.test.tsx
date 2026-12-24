import { QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import Index from "@/app/index";
import OnboardingRoute from "@/app/onboarding";
import { completeQrLogin, restoreSession } from "@/features/auth/auth-store";
import { queryClient } from "@/lib/query-client";
import { currentSession, useSessionStore } from "@/lib/session";
import { keychain, settings } from "../phone";
import { useRoute } from "../router";
import { type Account, createAccount, ORIGIN } from "./gaia";

const SOON = { timeout: 15_000 };

function App() {
  const path = useRoute((state) => state.path);
  return (
    <QueryClientProvider client={queryClient}>
      {path === "/onboarding" ? <OnboardingRoute /> : null}
      {path === "/" ? <Index /> : null}
      {path === "/login" ? <div data-testid="login" /> : null}
    </QueryClientProvider>
  );
}

/** Opens the app as iOS does: with nothing in memory, only what the phone kept. */
async function openApp() {
  cleanup();
  queryClient.clear();
  useSessionStore.getState().setLoading();
  useRoute.getState().go("/");
  render(<App />);
  await act(restoreSession);
}

/** A phone this account has never been on, signed in by the web's code. */
async function useNewPhone(account: Account) {
  cleanup();
  keychain.clear();
  settings.clear();
  await completeQrLogin(ORIGIN, await account.qrCode());
}

async function tap(testID: string) {
  const target = await screen.findByTestId(testID, undefined, SOON);
  await act(async () => {
    fireEvent.click(target);
  });
}

async function answerTheFirstTwo() {
  await tap("onboarding-hello");
  await tap("option-founder");
  await tap("option-founder_team_updates");
  await tap("option-inbox");
  await tap("onboarding-continue");
  await screen.findByTestId("option-friend", undefined, SOON);
}

describe("onboarding on the phone, against a server", () => {
  let account: Account | undefined;
  const signIn = async (options: Parameters<typeof createAccount>[0]) => {
    account = await createAccount(options);
    await useNewPhone(account);
    await openApp();
  };
  /** The answers go out behind the next step, so the server has them a moment later. */
  const savedAnswers = (answers: Record<string, unknown>) =>
    waitFor(
      async () =>
        expect((await account?.me())?.onboarding.preferences).toMatchObject(
          answers,
        ),
      SOON,
    );
  beforeEach(() => useRoute.getState().go("/"));
  afterEach(async () => {
    cleanup();
    await account?.remove();
  });

  it("takes someone new from hello to their first chat", async () => {
    await signIn({});
    await answerTheFirstTwo();
    expect((await account.me()).onboarding.completed).toBe(false);
    await tap("option-friend");
    await screen.findByTestId("onboarding-keep-default", undefined, SOON);

    // Saved while they go on, so a phone lost here loses nothing.
    await savedAnswers({
      profession: "founder",
      needs: ["founder_team_updates", "inbox"],
      heard_from: "friend",
    });
    expect((await account.me()).onboarding.completed).toBe(false);

    await tap("onboarding-keep-default");
    await tap("onboarding-inbox-later");
    const chat = await screen.findByTestId("chat-screen", undefined, SOON);
    expect((await account.me()).onboarding.completed).toBe(true);
    const conversations = await account.conversations();
    expect(conversations).toHaveLength(1);
    expect(chat.dataset.conversation).toBe(conversations[0]);
    expect(currentSession()?.onboarded).toBe(true);
    expect((await account.me()).mascot).toMatchObject({ name: "GAIA" });

    await openApp();
    await screen.findByTestId("chat-screen", undefined, SOON);
  });

  it("comes back to the same question after the app is closed", async () => {
    await signIn({});
    await answerTheFirstTwo();

    await openApp();
    await screen.findByTestId("option-friend", undefined, SOON);
    expect(screen.queryByTestId("onboarding-hello")).toBeNull();

    await tap("option-friend");
    await savedAnswers({
      profession: "founder",
      needs: ["founder_team_updates", "inbox"],
      heard_from: "friend",
    });
  });

  it("does not ask again on another phone once the answers are saved", async () => {
    await signIn({});
    await answerTheFirstTwo();
    await tap("option-friend");
    await savedAnswers({ heard_from: "friend" });

    await useNewPhone(account);
    await openApp();
    await screen.findByTestId("onboarding-keep-default", undefined, SOON);
    expect(screen.queryByTestId("option-founder")).toBeNull();
  });

  it("keeps an answer in their own words", async () => {
    await signIn({});
    await tap("onboarding-hello");
    await tap("option-other");
    const box = screen.getByTestId("onboarding-own-words");
    fireEvent.change(box, { target: { value: "I keep bees" } });
    await tap("onboarding-own-words-send");
    await tap("option-something_else");
    fireEvent.change(box, { target: { value: "Honey orders" } });
    await tap("onboarding-own-words-send");
    await tap("onboarding-continue");
    await tap("option-friend");
    await savedAnswers({
      profession: "I keep bees",
      other_need: "Honey orders",
    });
  });

  it.each([
    ["never finished onboarding but has a chat", { chats: 1 }],
    ["finished it elsewhere and has no chat", { hasFinished: true }],
  ])("opens the chat for someone who %s", async (_who, options) => {
    await signIn(options);
    await screen.findByTestId("chat-screen", undefined, SOON);
    expect(useRoute.getState().path).toBe("/");
    await waitFor(() => expect(currentSession()?.onboarded).toBe(true));
  });
});

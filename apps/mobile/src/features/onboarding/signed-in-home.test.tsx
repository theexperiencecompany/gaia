import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import Index from "@/app/index";
import { useConversationListStore } from "@/features/chat/chat-stores";
import { queryClient } from "@/lib/query-client";
import { useSessionStore } from "@/lib/session";
import { useRoute } from "../../../test/router";

/** As long as anyone may look at the logo before their chat opens. */
const PATIENCE_MS = 4_100;

const USER = { id: "u1", email: "ada@example.com", name: "Ada" };
const CHAT = {
  id: "c1",
  title: "Lisbon",
  createdAt: new Date(0),
  updatedAt: new Date(0),
};

const answer = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });

/** Opens the app for someone signed in before this phone knew about onboarding. */
async function open(server: (url: string) => Promise<Response>) {
  const asked = vi.fn((url: string, options?: RequestInit) =>
    Promise.race([
      server(url),
      new Promise<never>((_, reject) => {
        options?.signal?.addEventListener("abort", () =>
          reject(new DOMException("Aborted", "AbortError")),
        );
      }),
    ]),
  );
  vi.stubGlobal("fetch", asked);
  useRoute.getState().go("/");
  useSessionStore.getState().setSession({
    origin: "https://gaia.test",
    token: "t",
    user: USER,
  });
  render(
    <QueryClientProvider client={queryClient}>
      <Index />
    </QueryClientProvider>,
  );
  await pass(0);
  return asked;
}
const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const isInChat = () => screen.queryByTestId("chat-screen") !== null;

describe("where the app opens after an update", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    queryClient.clear();
    useConversationListStore.setState({ conversations: [] });
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("opens the chat at once for someone with chats on this phone, without asking", async () => {
    useConversationListStore.setState({ conversations: [CHAT as never] });
    const asked = await open(() => new Promise(() => undefined));
    expect(isInChat()).toBe(true);
    expect(asked).not.toHaveBeenCalled();
  });

  it("opens the chat at once when offline", async () => {
    await open(() => Promise.reject(new TypeError("Network request failed")));
    await pass(100);
    expect(isInChat()).toBe(true);
  });

  it("opens the chat when the server never answers", async () => {
    await open(() => new Promise(() => undefined));
    await pass(PATIENCE_MS);
    expect(isInChat()).toBe(true);
  });

  it("opens the chat when the answer stops halfway", async () => {
    await open(async (_url) => {
      const half = answer({});
      vi.spyOn(half, "json").mockReturnValue(new Promise(() => undefined));
      return half;
    });
    await pass(PATIENCE_MS);
    expect(isInChat()).toBe(true);
  });

  it("does not take them out of the chat when a late answer says they are new", async () => {
    await open(
      () =>
        new Promise((resolve) =>
          setTimeout(
            () => resolve(answer({ completed: false, has_used_gaia: false })),
            PATIENCE_MS * 2,
          ),
        ),
    );
    await pass(PATIENCE_MS);
    expect(isInChat()).toBe(true);
    await pass(PATIENCE_MS * 4);
    expect(isInChat()).toBe(true);
    expect(useRoute.getState().path).toBe("/");
  });

  it.each([
    ["finished onboarding", { completed: true, has_used_gaia: false }],
    ["has used GAIA anywhere", { completed: false, has_used_gaia: true }],
    ["is on an older server, which cannot say", { completed: false }],
  ])("opens the chat for someone who %s", async (_who, status) => {
    await open(async () => answer(status));
    await pass(100);
    expect(isInChat()).toBe(true);
  });

  // They were sent to a chat they could not use: their chats need a plan, and they were asked for.
  it("asks the questions of someone new without a plan, whom the server refuses everything paid", async () => {
    await open(async (url) =>
      url.includes("/onboarding/status")
        ? answer({ completed: false, has_used_gaia: false })
        : answer(
            { message: "GAIA is paid only.", code: "subscription_required" },
            402,
          ),
    );
    await pass(100);
    expect(useRoute.getState().path).toBe("/onboarding");
  });

  it("asks the questions of someone new", async () => {
    await open(async () => answer({ completed: false, has_used_gaia: false }));
    await pass(100);
    expect(useRoute.getState().path).toBe("/onboarding");
  });
});

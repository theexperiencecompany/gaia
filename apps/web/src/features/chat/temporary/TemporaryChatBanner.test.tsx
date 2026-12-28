// @vitest-environment jsdom
import type { TemporaryChat } from "@shared/api/generated";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { useChatLook } from "@/features/chat/gaia/useChatLook";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import { TemporaryChatBanner } from "./TemporaryChatBanner";

vi.mock("@/features/chat/gaia/FeelingMascot", () => ({
  FeelingMascot: () => null,
}));

const OWN = {
  name: "Bo",
  skin: "cherry",
  eye_style: "pixel",
  headwear: "crown",
  gag: "ufo",
};

function Signed({ children }: Readonly<{ children: ReactNode }>) {
  const client = new QueryClient({
    defaultOptions: { queries: { enabled: false } },
  });
  client.setQueryData(CURRENT_USER_QUERY_KEY, { mascot: OWN });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

const open = (kind: TemporaryChat | null) =>
  useTemporaryChatStore.setState({
    next: null,
    chat: kind && { id: "c1", kind, isOnServer: true, isOver: false },
  });

afterEach(() => {
  cleanup();
  open(null);
});

describe("a temporary chat's banner", () => {
  const words = () =>
    render(<TemporaryChatBanner />, { wrapper: Signed }).container.textContent;

  it("is over no other chat", () => {
    expect(words()).toBe("");
  });

  it("says whether GAIA knows the user in it", () => {
    open("without_memory");
    expect(words()).toContain("I won't remember any of this. End it");
    cleanup();
    open("with_memory");
    expect(words()).toContain("I know you, but I won't remember this. End it");
  });
});

describe("GAIA's look in a chat", () => {
  const look = () =>
    renderHook(useChatLook, { wrapper: Signed }).result.current;

  it("is the user's own in an ordinary one", () => {
    expect(look()).toEqual(OWN);
  });

  it("goes undercover once a temporary one is chosen, on the user's own colours", () => {
    useTemporaryChatStore.setState({ next: "without_memory" });
    expect(look()).toMatchObject({
      skin: "cherry",
      eye_style: "pixel",
      headwear: "hoodie",
      eyewear: "shades",
      gag: undefined,
    });
  });
});

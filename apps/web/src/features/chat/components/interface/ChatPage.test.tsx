// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const route = vi.hoisted(() => ({ pathname: "/c" }));
vi.mock("next/navigation", () => ({
  useParams: () => ({}),
  usePathname: () => route.pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
vi.mock("@/components/ui/message-scroller", () => {
  const Passthrough = ({ children }: { children?: ReactNode }) => (
    <div>{children}</div>
  );
  return {
    MessageScrollerProvider: Passthrough,
    MessageScroller: Passthrough,
    MessageScrollerViewport: Passthrough,
    MessageScrollerContent: Passthrough,
    MessageScrollerButton: () => null,
    useMessageScroller: () => ({ scrollToEnd: vi.fn() }),
  };
});
vi.mock("@/features/chat/components/composer/Composer", () => ({
  default: () => <textarea aria-label="Message" />,
}));
vi.mock("@/features/chat/components/composer/PaywallNotice", () => ({
  PaywallNotice: () => null,
}));
vi.mock("@/features/chat/components/interface/sections/ChatSection", () => ({
  ChatSection: () => <p>transcript</p>,
}));
vi.mock(
  "@/features/chat/components/interface/sections/ChatSuggestions",
  () => ({
    ChatSuggestions: () => null,
  }),
);
vi.mock(
  "@/features/chat/components/interface/founder-letter/FounderLetter",
  () => ({ FounderLetter: () => null }),
);
vi.mock("@/features/chat/components/files/FileDropModal", () => ({
  FileDropModal: () => null,
}));
vi.mock("@/features/setup-wizard/components/SetupChecklistBanner", () => ({
  SetupChecklistBanner: () => null,
}));
vi.mock("@/features/chat/gaia/GaiaSlot", () => ({ GaiaSlot: () => null }));
vi.mock("@/features/chat/gaia/useNewChatOpening", () => ({
  useNewChatOpening: () => ({ greeting: "Morning", suggestions: [] }),
  useNewChatGaia: () => ({ act: {} }),
}));
vi.mock("@/features/chat/hooks/useConversationSync", () => ({
  useConversationSync: () => undefined,
}));
vi.mock(
  "@/features/chat/components/interface/hooks/useActiveConversation",
  () => ({ useActiveConversation: () => undefined }),
);
vi.mock(
  "@/features/chat/components/interface/hooks/useVoiceModeControls",
  () => ({
    useVoiceModeControls: () => ({ voiceModeActive: false }),
  }),
);
vi.mock(
  "@/features/chat/components/interface/hooks/useWorkflowAutoSend",
  () => ({ useWorkflowAutoSend: () => undefined }),
);
vi.mock("@/features/chat/live/useLiveChat", () => ({
  useOpenConversation: () => undefined,
}));

import { useChatStore } from "@/stores/chatStore";
import ChatPage from "./ChatPage";

afterEach(() => {
  cleanup();
  route.pathname = "/c";
  useChatStore.getState().setActiveConversationId(null);
});

describe("the message box of a new chat", () => {
  it("is the same focused element once the first send opens the conversation", async () => {
    render(<ChatPage />);
    const box = screen.getByRole<HTMLTextAreaElement>("textbox");
    box.focus();

    act(() => {
      route.pathname = "/c/conv-1";
      useChatStore.getState().setActiveConversationId("conv-1");
    });
    await screen.findByText("transcript");

    expect(screen.getByRole("textbox")).toBe(box);
    expect(document.activeElement).toBe(box);
  });
});

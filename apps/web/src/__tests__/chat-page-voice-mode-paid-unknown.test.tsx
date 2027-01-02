// @vitest-environment jsdom
//
// Regression coverage for the "paying user sees free-tier UI on reload" bug,
// specifically the voice-mode gate in ChatPage's MainChat: it used to read
// `subscriptionStatus?.is_subscribed` directly from the raw (possibly
// disabled/never-fetched) subscription-status query, so a cold cache read
// as "not subscribed" and a paying user got the upgrade paywall instead of
// entering voice mode. The fix routes through `useIsPaid()` and its
// `isUnknown` flag: never treat "unknown" as "not paid".
import { act, render, screen } from "@testing-library/react";
import { useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

let isPaid = false;
let isUnknown = false;

vi.mock("@/features/pricing/hooks/useIsPaid", () => ({
  useIsPaid: () => ({ isPaid, isUnknown }),
}));

const openUpgradeModal = vi.fn();
const enterVoiceMode = vi.fn();
const exitVoiceMode = vi.fn();
const prefetchConnectionDetails = vi.fn();
const track = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

vi.mock("@/i18n/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/components/ui/message-scroller", () => ({
  MessageScrollerProvider: ({ children }: { children: React.ReactNode }) =>
    children,
  useMessageScroller: () => ({ scrollToEnd: vi.fn() }),
}));

vi.mock("@/features/chat/api/chatApi", () => ({
  chatApi: { markAsRead: vi.fn().mockResolvedValue(undefined) },
}));

// The box people type in, and the composerProps MainChat builds for it: the
// tests call its voice-mode handlers directly, exactly as a click or hover would.
let capturedComposerProps: {
  onVoiceModeHover: () => void;
  voiceModeActive: () => void;
} | null = null;

vi.mock("@/features/chat/components/composer/Composer", () => ({
  default: (props: NonNullable<typeof capturedComposerProps>) => {
    capturedComposerProps = props;
    return <textarea aria-label="Message" />;
  },
}));

vi.mock("@/features/chat/components/composer/PaywallNotice", () => ({
  PaywallNotice: () => null,
}));

vi.mock("@/features/chat/gaia/useNewChatOpening", () => ({
  useNewChatOpening: () => ({ greeting: "Hello", line: null, suggestions: [] }),
  useNewChatGaia: () => ({ act: undefined }),
}));

vi.mock("@/features/chat/gaia/GaiaSlot", () => ({ GaiaSlot: () => null }));

vi.mock(
  "@/features/chat/components/interface/sections/ChatSuggestions",
  () => ({ ChatSuggestions: () => null }),
);

vi.mock("@/features/setup-wizard/components/SetupChecklistBanner", () => ({
  SetupChecklistBanner: () => null,
}));

vi.mock("@/features/chat/gaia/GaiaStage", () => ({
  GaiaStage: ({ children }: { children: React.ReactNode }) => children,
}));

vi.mock("@/features/chat/components/files/FileDropModal", () => ({
  FileDropModal: () => null,
}));

vi.mock(
  "@/features/chat/components/interface/founder-letter/FounderLetter",
  () => ({
    FounderLetter: () => null,
  }),
);

let firstMessageArrives: () => void = () => undefined;
vi.mock("@/features/chat/components/interface/hooks/useChatLayout", () => ({
  useChatLayout: () => {
    const [hasMessages, setHasMessages] = useState(false);
    firstMessageArrives = () => setHasMessages(true);
    return {
      hasMessages,
      chatRef: { current: null },
      inputRef: { current: null },
      fileUploadRef: { current: null },
      convoIdParam: null,
    };
  },
}));

vi.mock("@/features/chat/components/interface/layouts/ChatTranscript", () => ({
  ChatTranscript: () => <p>The messages</p>,
}));

vi.mock(
  "@/features/chat/components/voice-agent/hooks/useConnectionDetails",
  () => ({
    usePrefetchConnectionDetails: () => prefetchConnectionDetails,
  }),
);

vi.mock(
  "@/features/chat/components/voice-agent/VoiceControlBarContainer",
  () => ({
    VoiceControlBarContainer: ({ children }: { children: React.ReactNode }) =>
      children,
    VoiceControlBarSlot: () => null,
  }),
);

vi.mock("@/features/chat/components/voice-agent/VoiceModeBackground", () => ({
  VoiceModeBackground: () => null,
}));

vi.mock("@/features/chat/hooks/useConversationSync", () => ({
  // The on-open sync — irrelevant to the voice-mode gate under test.
  useConversationSync: () => undefined,
}));

vi.mock("@/features/chat/live/useLiveChat", () => ({
  // The conversation's events stream — irrelevant to the voice-mode gate under test.
  useOpenConversation: () => undefined,
}));

vi.mock("@/features/onboarding/hooks/useReportFirstChatOpened", () => ({
  // Onboarding's funnel report on the seeded chat — irrelevant to the voice-mode gate.
  useReportFirstChatOpened: () => undefined,
}));

vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  // Refreshes the integrations catalog — irrelevant to the voice-mode gate.
  useIntegrations: () => undefined,
}));

vi.mock("@/hooks/ui/useDragAndDrop", () => ({
  useDragAndDrop: () => ({ isDragging: false, dragHandlers: {} }),
}));

const { sendMessage } = vi.hoisted(() => ({ sendMessage: vi.fn() }));
vi.mock("@/features/chat/live/sendMessage", () => ({ sendMessage }));

vi.mock("@/lib/analytics", () => ({
  track: (...args: unknown[]) => track(...args),
}));

vi.mock("@/lib/db/chatDb", () => ({
  db: { updateConversationFields: vi.fn() },
}));

vi.mock("@/lib/toast", () => ({
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}));

vi.mock("@/services/syncService", () => ({
  conversationActions: { open: vi.fn(async () => undefined) },
  syncSingleConversation: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/stores/chatStore", () => ({
  useChatStore: Object.assign(
    (selector: (s: unknown) => unknown) =>
      selector({ setActiveConversationId: vi.fn() }),
    {
      getState: () => ({
        conversations: [],
        activeConversationId: null,
        clearOptimisticMessage: vi.fn(),
      }),
    },
  ),
}));

let pendingPrompt: string | null = null;
const clearPendingPrompt = vi.fn(() => {
  pendingPrompt = null;
});

vi.mock("@/stores/composerStore", () => ({
  useComposerTextActions: () => ({ clearPendingPrompt }),
  usePendingPrompt: () => pendingPrompt,
  useIsTyping: () => false,
  useComposerStore: Object.assign(
    (selector: (s: unknown) => unknown) =>
      selector({ selectedWorkflow: null, workflowAutoSend: false }),
    {
      getState: () => ({ clearSelectedWorkflow: vi.fn() }),
      setState: vi.fn(),
    },
  ),
}));

vi.mock("@/stores/upgradeModalStore", () => ({
  useUpgradeModalStore: (selector: (s: unknown) => unknown) =>
    selector({ openModal: openUpgradeModal }),
}));

vi.mock("@/stores/voiceModeStore", () => ({
  useDiscoveredConversationId: () => null,
  useVoiceModeActions: () => ({ enterVoiceMode, exitVoiceMode }),
  useVoiceModeActive: () => false,
}));

import ChatPage from "@/features/chat/components/interface/ChatPage";

describe("ChatPage voice-mode gate — plan status unknown vs. known-free", () => {
  beforeEach(() => {
    isPaid = false;
    isUnknown = false;
    capturedComposerProps = null;
    openUpgradeModal.mockReset();
    enterVoiceMode.mockReset();
    prefetchConnectionDetails.mockReset();
    track.mockReset();
  });

  it("opens the pricing modal instead of entering voice mode for a known-free user", () => {
    isPaid = false;
    isUnknown = false;
    render(<ChatPage />);

    act(() => capturedComposerProps?.voiceModeActive());

    expect(openUpgradeModal).toHaveBeenCalledTimes(1);
    expect(enterVoiceMode).not.toHaveBeenCalled();
  });

  it("enters voice mode for a paid user", () => {
    isPaid = true;
    isUnknown = false;
    render(<ChatPage />);

    act(() => capturedComposerProps?.voiceModeActive());

    expect(openUpgradeModal).not.toHaveBeenCalled();
    expect(enterVoiceMode).toHaveBeenCalledTimes(1);
  });

  it("lets voice mode proceed (does not paywall) while the subscription status is still unknown", () => {
    isPaid = false;
    isUnknown = true;
    render(<ChatPage />);

    act(() => capturedComposerProps?.voiceModeActive());

    // Before the fix this read `subscriptionStatus?.is_subscribed` off the raw
    // query — `undefined` mid-fetch — so a paying user got the paywall here.
    expect(openUpgradeModal).not.toHaveBeenCalled();
    expect(enterVoiceMode).toHaveBeenCalledTimes(1);
  });

  it("does not warm the voice session token on hover while the subscription status is still unknown", () => {
    isPaid = false;
    isUnknown = true;
    render(<ChatPage />);

    act(() => capturedComposerProps?.onVoiceModeHover());

    expect(prefetchConnectionDetails).not.toHaveBeenCalled();
  });

  it("warms the voice session token on hover for a paid user", () => {
    isPaid = true;
    isUnknown = false;
    render(<ChatPage />);

    act(() => capturedComposerProps?.onVoiceModeHover());

    expect(prefetchConnectionDetails).toHaveBeenCalledTimes(1);
  });
});

// Mounted here, not in its own file: the mock preamble above is the only harness that boots ChatPage.
describe("the message box when a new chat gets its first message", () => {
  it("keeps what someone is typing, and their place in it", async () => {
    render(<ChatPage />);
    const box = screen.getByLabelText<HTMLTextAreaElement>("Message");
    box.focus();
    box.value = "my second message";

    act(() => firstMessageArrives());
    await screen.findByText("The messages");

    expect(screen.getByLabelText("Message")).toBe(box);
    expect(document.activeElement).toBe(box);
  });
});

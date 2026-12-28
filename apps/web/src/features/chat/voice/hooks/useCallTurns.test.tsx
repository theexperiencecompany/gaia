// @vitest-environment jsdom
import { insertFrame, replyItem, userItem } from "@shared/conversation/testing";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  act,
  cleanup,
  render,
  renderHook,
  screen,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const room = vi.hoisted(() => ({
  state: "listening",
  isTalking: false,
  transcriptions: [] as Array<{
    text: string;
    streamInfo: { id: string };
    participantInfo: { identity: string };
  }>,
}));

vi.mock("@livekit/components-react", () => ({
  useIsSpeaking: () => room.isTalking,
  useLocalParticipant: () => ({ localParticipant: { identity: "user-1" } }),
  useTranscriptions: () => room.transcriptions,
  useVoiceAssistant: () => ({ state: room.state }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "conv-1" }),
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/i18n/navigation", () => ({
  Link: ({ children }: { children: ReactNode }) => <span>{children}</span>,
  usePathname: () => "/c/conv-1",
  useRouter: () => ({ push: vi.fn() }),
}));
vi.mock("@/components/ui/message-scroller", () => ({
  MessageScrollerItem: ({ children }: { children: ReactNode }) => (
    <div data-testid="row">{children}</div>
  ),
}));
vi.mock("@/features/chat/components/image/GeneratedImageSheet", () => ({
  default: () => null,
}));
vi.mock("@/features/chat/components/bubbles/bot/SearchedImageDialog", () => ({
  default: () => null,
}));
vi.mock("@/features/chat/voice/landInChat", () => ({ landInChat: vi.fn() }));

import ChatRenderer from "@/features/chat/components/interface/ChatRenderer";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import { useChatStore } from "@/stores/chatStore";
import { currentCall, useVoiceModeActions } from "@/stores/voiceModeStore";
import { useCallTurns } from "./useCallTurns";

const CONVERSATION = "conv-1";
const SPOKEN = "what is on today";
const ANSWER = "You have two meetings";
const queryClient = new QueryClient();

function CallInChat() {
  useCallTurns(true, false);
  return <ChatRenderer />;
}

const page = () => (
  <QueryClientProvider client={queryClient}>
    <CallInChat />
  </QueryClientProvider>
);
const say = (text: string) => {
  room.transcriptions = [
    {
      text,
      streamInfo: { id: "tr-1" },
      participantInfo: { identity: "user-1" },
    },
  ];
};
const rowsWith = (text: string) =>
  screen
    .queryAllByTestId("row")
    .filter((row) => row.textContent?.includes(text)).length;
const arrive = (...frames: ReturnType<typeof insertFrame>[]) =>
  act(() =>
    useLiveConversationStore.getState().applyFrames(CONVERSATION, frames),
  );

beforeEach(() => {
  vi.spyOn(console, "error").mockImplementation(vi.fn());
  room.state = "listening";
  room.isTalking = false;
  room.transcriptions = [];
  useLiveConversationStore.setState({ conversations: {} });
  useChatStore.setState({
    activeConversationId: CONVERSATION,
    optimisticMessage: null,
  });
  renderHook(useVoiceModeActions).result.current.enterVoiceMode(CONVERSATION);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("a spoken turn", () => {
  it("is in the message box until the chat shows it, and is answered once", () => {
    const { rerender } = render(page());
    expect(currentCall()).toMatchObject({ phase: "waiting", heard: "" });

    say(SPOKEN);
    rerender(page());
    expect(currentCall()).toMatchObject({ phase: "you", heard: SPOKEN });
    expect(rowsWith(SPOKEN)).toBe(0);

    arrive(insertFrame(userItem("m1", 1, SPOKEN)));
    expect(currentCall()).toMatchObject({ phase: "working", heard: "" });
    expect(rowsWith(SPOKEN)).toBe(1);

    arrive(insertFrame(replyItem("a1", 2, ANSWER, "answered")));
    expect(currentCall().phase).toBe("working");

    room.state = "speaking";
    rerender(page());
    expect(currentCall().phase).toBe("gaia");

    room.state = "listening";
    rerender(page());
    expect(currentCall().phase).toBe("waiting");
    expect(rowsWith(SPOKEN)).toBe(1);
    expect(rowsWith(ANSWER)).toBe(1);
  });

  it("waits for a voice that is slow to start, as long as the answer has words", () => {
    vi.useFakeTimers();
    say(SPOKEN);
    const { rerender } = render(page());
    arrive(
      insertFrame(userItem("m1", 1, SPOKEN)),
      insertFrame(replyItem("a1", 2, ANSWER, "answered")),
    );
    act(() => vi.advanceTimersByTime(8000));
    expect(currentCall().phase).toBe("working");

    room.state = "speaking";
    rerender(page());
    expect(currentCall().phase).toBe("gaia");
    vi.useRealTimers();
  });

  it("is yours as soon as you have talked over GAIA, before a word is recognised", () => {
    room.state = "speaking";
    const { rerender } = render(page());
    expect(currentCall().phase).toBe("gaia");

    room.isTalking = true;
    room.state = "listening";
    rerender(page());
    expect(currentCall()).toMatchObject({ phase: "you", heard: "" });

    room.isTalking = false;
    rerender(page());
    expect(currentCall().phase).toBe("waiting");
  });
});

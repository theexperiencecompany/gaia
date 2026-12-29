"use client";

import React, {
  lazy,
  type ReactNode,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
} from "react";
import {
  MessageScrollerProvider,
  useMessageScroller,
} from "@/components/ui/message-scroller";
import Composer from "@/features/chat/components/composer/Composer";
import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";

import { FileDropModal } from "@/features/chat/components/files/FileDropModal";
import { FounderLetter } from "@/features/chat/components/interface/founder-letter/FounderLetter";
import { useActiveConversation } from "@/features/chat/components/interface/hooks/useActiveConversation";
import { useChatLayout } from "@/features/chat/components/interface/hooks/useChatLayout";
import { useVoiceModeControls } from "@/features/chat/components/interface/hooks/useVoiceModeControls";
import { useWorkflowAutoSend } from "@/features/chat/components/interface/hooks/useWorkflowAutoSend";
import { NewChatLayout } from "@/features/chat/components/interface/layouts/NewChatLayout";
import { VoiceControlBarPending } from "@/features/chat/components/voice-agent/VoiceControlBarPending";
import { VoiceModeBackground } from "@/features/chat/components/voice-agent/VoiceModeBackground";
import { useConversationSync } from "@/features/chat/hooks/useConversationSync";
import { useTemporaryChatStore } from "@/features/chat/live/temporaryChat";
import { useOpenConversation } from "@/features/chat/live/useLiveChat";
import { TemporaryChatOver } from "@/features/chat/temporary/TemporaryChatOver";
import { useDragAndDrop } from "@/hooks/ui/useDragAndDrop";
import { toast } from "@/lib/toast";
import { useChatStore } from "@/stores/chatStore";

// LiveKit (~125 KB gzip) loads only when the user starts voice mode.
const VoiceSession = lazy(() =>
  import("@/features/chat/components/voice-agent/VoiceSession").then(
    (module) => ({ default: module.VoiceSession }),
  ),
);

// The transcript (markdown, every tool card: ~250 KB gzip) loads beside the page, so a new chat never waits for it.
const loadTranscript = () =>
  import("@/features/chat/components/interface/layouts/ChatWithMessages").then(
    (module) => ({ default: module.ChatWithMessages }),
  );
const ChatWithMessages = lazy(loadTranscript);

const MainChat = React.memo(function MainChat() {
  useWorkflowAutoSend();

  const { hasMessages, chatRef, inputRef, fileUploadRef, convoIdParam } =
    useChatLayout();

  // Preload transcript immediately for existing chats, or on browser idle in
  // production for fresh /c (skipped in dev to avoid speculative compilation).
  useEffect(() => {
    if (convoIdParam) {
      void loadTranscript();
      return;
    }
    if (
      typeof window === "undefined" ||
      process.env.NODE_ENV === "development"
    ) {
      return;
    }
    if ("requestIdleCallback" in window) {
      const id = window.requestIdleCallback(() => void loadTranscript(), {
        timeout: 2000,
      });
      return () => window.cancelIdleCallback(id);
    }
    const timer = setTimeout(() => void loadTranscript(), 1200);
    return () => clearTimeout(timer);
  }, [convoIdParam]);

  useConversationSync(convoIdParam || null);
  useActiveConversation(convoIdParam);
  // The store's id, not the route's: a new chat's minted id never reaches useParams.
  const activeConversationId = useChatStore(
    (state) => state.activeConversationId,
  );
  const isOver = useTemporaryChatStore((state) => state.chat?.isOver === true);
  useOpenConversation(isOver ? null : activeConversationId);

  // Imperative scroll control from the message scroller — used by the
  // composer to snap to the live edge on send and when switching chats.
  const { scrollToEnd } = useMessageScroller();
  const scrollToBottom = useCallback(() => {
    scrollToEnd();
  }, [scrollToEnd]);

  // Snap to the bottom when switching between conversations without remounting the scroller.
  useEffect(() => {
    if (convoIdParam) {
      requestAnimationFrame(() => scrollToEnd());
    }
  }, [convoIdParam, scrollToEnd]);

  const handleFileDrop = useCallback(
    (files: File[]) => {
      if (!fileUploadRef.current) {
        toast.error("File upload isn't available during a voice call");
        return;
      }
      fileUploadRef.current.attachFiles(files);
    },
    [fileUploadRef],
  );

  const { isDragging, dragHandlers } = useDragAndDrop({
    onDrop: handleFileDrop,
    multiple: true,
  });

  const { voiceModeActive, onVoiceModeHover, startVoiceMode, endVoiceCall } =
    useVoiceModeControls(convoIdParam);

  const composerProps = useMemo(
    () => ({
      inputRef,
      scrollToBottom,
      fileUploadRef,
      hasMessages: Boolean(convoIdParam) || hasMessages,
      onVoiceModeHover,
      voiceModeActive: startVoiceMode,
    }),
    [
      inputRef,
      scrollToBottom,
      fileUploadRef,
      convoIdParam,
      hasMessages,
      onVoiceModeHover,
      startVoiceMode,
    ],
  );

  // Existing conversations (/c/[id]), voice mode, and chats with messages stay
  // on the transcript layout so opening a conversation never flashes NewChatLayout
  // or fires /user/moment while IndexedDB restores.
  const useMessagesLayout =
    Boolean(convoIdParam) || voiceModeActive || hasMessages;

  if (voiceModeActive) {
    const renderVoiceConversation = (bottomBar: ReactNode) => (
      <>
        <VoiceModeBackground />
        <Suspense fallback={bottomBar}>
          <ChatWithMessages
            chatRef={chatRef}
            dragHandlers={dragHandlers}
            bottomBar={bottomBar}
          />
        </Suspense>
      </>
    );
    return (
      // `isolate` creates a stacking context so the gradient (z-index: -10)
      // paints behind content but ABOVE the ancestor <main>'s bg-zinc —
      // without it, the parent's background covers the gradient entirely.
      <div className="relative isolate flex h-full min-h-0 flex-col">
        {/* Only the voice bar waits for LiveKit; the conversation stays up meanwhile. */}
        <Suspense
          fallback={renderVoiceConversation(
            <VoiceControlBarPending onEndCall={endVoiceCall} />,
          )}
        >
          <VoiceSession
            onEndCall={endVoiceCall}
            renderConversation={renderVoiceConversation}
          />
        </Suspense>
      </div>
    );
  }

  const newChat = (
    <NewChatLayout dragHandlers={dragHandlers} composerProps={composerProps} />
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <FileDropModal isDragging={isDragging} />
      {/* The founder's letter — bottom-right of every chat, hidden during voice calls. */}
      <FounderLetter hidden={voiceModeActive} />

      {useMessagesLayout ? (
        <Suspense fallback={newChat}>
          <ChatWithMessages
            chatRef={chatRef}
            dragHandlers={dragHandlers}
            bottomBar={
              isOver ? (
                <TemporaryChatOver />
              ) : (
                <>
                  <PaywallNotice className="mb-10" />
                  <Composer {...composerProps} />
                </>
              )
            }
          />
        </Suspense>
      ) : (
        newChat
      )}
    </div>
  );
});

// The provider owns transcript scroll state (stick-to-bottom, scroll button,
// imperative scrollToEnd) for everything below — including the composer slot.
const ChatPage = React.memo(function ChatPage() {
  return (
    <MessageScrollerProvider autoScroll defaultScrollPosition="end">
      <MainChat />
    </MessageScrollerProvider>
  );
});

export default ChatPage;

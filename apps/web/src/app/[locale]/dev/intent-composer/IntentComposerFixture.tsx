"use client";

import { applyFrame, EMPTY_CONVERSATION_VIEW } from "@shared/conversation";
import { replyItem, screenFrame, userItem } from "@shared/conversation/testing";
import type React from "react";
import { useCallback, useEffect, useRef } from "react";

import { MessageScrollerProvider } from "@/components/ui/message-scroller";
import Composer from "@/features/chat/components/composer/Composer";
import IntentSuggestions from "@/features/chat/components/composer/IntentSuggestions";
import { PaywallNotice } from "@/features/chat/components/composer/PaywallNotice";
import { ChatWithMessages } from "@/features/chat/components/interface/layouts/ChatWithMessages";
import { NewChatLayout } from "@/features/chat/components/interface/layouts/NewChatLayout";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import { useChatStore } from "@/stores/chatStore";

const USER_TEXT =
  "need flights to Bangalore for the pitch tomorrow, cheapest one before 10";

const BOT_TEXT =
  "Found one. The 5am Akasa flight lands at 7:10, and it's the cheapest at ₹5,312. I've filled in both your details — you just need to pay 👇";

const DEV_CONVERSATION_ID = "dev-intent";

export default function IntentComposerFixture({
  conversation,
}: {
  conversation: boolean;
}) {
  const chatRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const fileUploadRef = useRef<{
    attachFiles: (files: File[]) => Promise<void>;
  } | null>(null);
  const noop = useCallback(() => undefined, []);
  const noopDrag = useCallback((_event: React.DragEvent<HTMLElement>) => {
    return undefined;
  }, []);

  useEffect(() => {
    if (!conversation) return;

    const reply = {
      ...replyItem("r1", 2, [BOT_TEXT], "answered"),
      follow_up_actions: [
        "Book a hotel",
        "Find a rental car",
        "Add to calendar",
      ],
    };
    const outcome = applyFrame(
      EMPTY_CONVERSATION_VIEW,
      screenFrame([userItem("u1", 1, USER_TEXT), reply]),
    );
    if (outcome.status !== "applied") return;

    useLiveConversationStore.setState({
      conversations: {
        [DEV_CONVERSATION_ID]: {
          view: outcome.view,
          sends: {},
          olderBefore: null,
        },
      },
    });
    useChatStore.getState().setActiveConversationId(DEV_CONVERSATION_ID);

    return () => {
      useLiveConversationStore.getState().discard(DEV_CONVERSATION_ID);
      useChatStore.getState().setActiveConversationId(null);
    };
  }, [conversation]);

  const dragHandlers = {
    onDragEnter: noopDrag,
    onDragOver: noopDrag,
    onDragLeave: noopDrag,
    onDrop: noopDrag,
  };

  const composerProps = {
    inputRef,
    scrollToBottom: noop,
    fileUploadRef,
    hasMessages: conversation,
    voiceModeActive: noop,
  };

  return (
    <div
      className="h-screen w-full bg-[#0f1014] text-zinc-100"
      data-testid="intent-composer-fixture"
    >
      {conversation ? (
        <MessageScrollerProvider autoScroll defaultScrollPosition="end">
          <ChatWithMessages
            bottomBar={
              <>
                <PaywallNotice className="mb-10" />
                <IntentSuggestions placement="above" />
                <Composer {...composerProps} />
              </>
            }
            chatRef={chatRef}
            dragHandlers={dragHandlers}
          />
        </MessageScrollerProvider>
      ) : (
        <NewChatLayout
          composerProps={composerProps}
          dragHandlers={dragHandlers}
          dummySectionRef={chatRef}
        />
      )}
    </div>
  );
}

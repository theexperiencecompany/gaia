import { sendDecision } from "@gaia/shared/cards/sendDecision";
import { DISPLAY_STATE, sendingLoadingRow } from "@gaia/shared/conversation";
import { useQuery } from "@tanstack/react-query";
import { useIsFocused, useRouter } from "expo-router";
import { useRef, useState } from "react";
import { Keyboard } from "react-native";
import { useConversationListStore } from "@/features/chat/chat-stores";
import {
  conversationActions,
  useOpenedConversationSync,
} from "@/features/chat/conversation-sync";
import { useDraftStore } from "@/features/chat/draft-store";
import { waitingAsks } from "@/features/chat/gaia/asks";
import { tapOnFirstChip } from "@/features/chat/gaia/first-chat";
import { useChatActivity } from "@/features/chat/gaia/useChatActivity";
import { useWorkingLine } from "@/features/chat/gaia/useWorkingLine";
import {
  retryMessage,
  sendMessage,
  stopConversation,
  useLiveConversation,
  useOpenConversation,
} from "@/features/chat/live-store";
import { useNewChatContent } from "@/features/chat/new-chat/useNewChatContent";
import { useMyMascot } from "@/features/mascot/hooks/useMyMascot";
import { takeLeftPlace } from "@/features/mascot/left-place";
import { useOfferOnOpen } from "@/features/notifications/useOfferOnOpen";
import { useFollowTimezone } from "@/features/settings/hooks/useFollowTimezone";
import { accountQuery } from "@/features/settings/settings-api";
import { useSessionStore } from "@/lib/session";
import type { TextInputRef } from "@/ui/SearchField";
import { ChatDrawer } from "./chat/ChatDrawer";
import { ChatSidebar } from "./chat/ChatSidebar";
import { ChatStage } from "./chat/ChatStage";
import { composeChatRows, withWorkingLine } from "./chat/chat-rows";
import { emptyChat } from "./chat/empty-chat";

function showConversation(id: string | null): void {
  conversationActions.open(id).catch((error: unknown) => {
    console.warn("[chat] failed to mark as read:", error);
  });
}

/** One thread at a time, with the chats list behind it. */
export function ChatScreen() {
  const router = useRouter();
  const session = useSessionStore((state) => state.session);
  useFollowTimezone(session !== null);
  const activeId = useConversationListStore(
    (state) => state.activeConversationId,
  );
  const [drawerOpen, setDrawerOpen] = useState(false);
  const draft = useDraftStore((state) => state.draft);
  const setDraft = useDraftStore((state) => state.setDraft);
  const inputRef = useRef<TextInputRef>(null);

  const opened = useOpenedConversationSync(activeId);

  useOpenConversation(activeId);
  const { view, sends } = useLiveConversation(activeId);
  useOfferOnOpen(session !== null && !drawerOpen && !opened.isLoading);

  const loading = sendingLoadingRow(view, sends);
  const asks = waitingAsks(view);
  const working = useWorkingLine(view, loading);
  const activity = useChatActivity(activeId, view, loading);
  // While it asks, GAIA is at the message box and not beside a line.
  const rows = withWorkingLine(
    composeChatRows(view, sends, new Date()),
    asks.length > 0 ? null : working,
  );
  const mascot = useMyMascot();
  const [gaiaFrom] = useState(takeLeftPlace);
  const isInFront = useIsFocused();

  const { data: account } = useQuery({
    ...accountQuery,
    enabled: session !== null,
  });
  const firstChat = account?.onboarding?.getting_started_conversation_id;

  const handleSend = () => {
    const text = draft.trim();
    const { replyTo, setReplyTo, attachments, setAttachments, tool, setTool } =
      useDraftStore.getState();
    const files = attachments.flatMap(({ uploaded }) => uploaded ?? []);
    if (!text && files.length === 0 && !tool) return;
    setDraft("");
    setReplyTo(null);
    setAttachments(() => []);
    setTool(null);
    sendMessage(activeId, { text, replyTo, files, tool });
  };

  const handleStop = () => {
    if (!activeId) return;
    void stopConversation(activeId).catch((error: unknown) => {
      console.warn("[chat] stop failed:", error);
    });
  };

  const handleRetry = (rowId: string) => {
    if (!activeId) return;
    void retryMessage(activeId, rowId).catch((error: unknown) => {
      console.warn("[chat] retry failed:", error);
    });
  };

  const handleFollowUp = (action: string) => {
    const does =
      activeId !== null && activeId === firstChat
        ? tapOnFirstChip(action, rows)
        : "fill";
    if (does === "send") {
      sendMessage(activeId, {
        text: action,
        replyTo: null,
        files: [],
        tool: null,
      });
      return;
    }
    if (does === "fill") setDraft(action);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const handleNewChat = () => {
    Keyboard.dismiss();
    showConversation(null);
    setDrawerOpen(false);
    setDraft("");
  };

  const handleAskGaia = (question: string) => {
    handleNewChat();
    setDraft(question);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const handleSelectChat = (id: string) => {
    Keyboard.dismiss();
    showConversation(id);
    setDrawerOpen(false);
    setDraft("");
  };

  const newChat = useNewChatContent(
    session !== null && activeId === null && isInFront,
    (text) => {
      setDraft(text);
      requestAnimationFrame(() => inputRef.current?.focus());
    },
  );

  if (!session) return null;

  const isNewChat = activeId === null;
  const emptyMode = emptyChat(isNewChat, opened);

  return (
    <ChatDrawer
      isOpen={drawerOpen}
      onOpen={() => setDrawerOpen(true)}
      onClose={() => setDrawerOpen(false)}
      sidebar={
        <ChatSidebar
          user={session.user}
          onSelectChat={handleSelectChat}
          onNewChat={handleNewChat}
          onClose={() => setDrawerOpen(false)}
          isOpen={drawerOpen}
          onAskGaia={handleAskGaia}
        />
      }
    >
      <ChatStage
        rows={rows}
        emptyMode={emptyMode}
        failure={{ error: opened.error, onRetry: () => void opened.refetch() }}
        draft={draft}
        onChangeDraft={setDraft}
        onSend={handleSend}
        onStop={handleStop}
        onRetry={handleRetry}
        onFollowUp={handleFollowUp}
        onSuggestion={setDraft}
        busy={loading.visible || view.display !== DISPLAY_STATE.IDLE}
        inputRef={inputRef}
        asks={asks}
        onDecide={(approvalId, decision, feedback) =>
          sendDecision(approvalId, decision, { feedback })
        }
        newChat={newChat}
        mascot={mascot}
        activity={activity}
        gaiaFrom={gaiaFrom}
        isGaiaAlive={isInFront}
        onOpenWardrobe={() => router.push("/wardrobe")}
        onOpenSidebar={() => setDrawerOpen(true)}
        onNewChat={handleNewChat}
      />
    </ChatDrawer>
  );
}

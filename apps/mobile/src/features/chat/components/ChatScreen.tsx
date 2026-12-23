import {
  DISPLAY_STATE,
  DISPLAY_STATUS_TEXT,
  sendingLoadingRow,
} from "@gaia/shared/conversation";
import { getRandomThinkingMessage } from "@gaia/shared/utils";
import { useEffect, useRef, useState } from "react";
import { Keyboard, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { useConversationListStore } from "@/features/chat/chat-stores";
import {
  conversationActions,
  useOpenedConversationSync,
} from "@/features/chat/conversation-sync";
import { useDraftStore } from "@/features/chat/draft-store";
import {
  retryMessage,
  sendMessage,
  stopConversation,
  useLiveConversation,
  useOpenConversation,
} from "@/features/chat/live-store";
import { offerWhileWorking } from "@/features/notifications/offer";
import { useFollowTimezone } from "@/features/settings/hooks/useFollowTimezone";
import { useSessionStore } from "@/lib/session";
import type { TextInputRef } from "@/ui/SearchField";
import { colors } from "@/ui/theme";
import { ChatDrawer } from "./chat/ChatDrawer";
import { ChatHeader } from "./chat/ChatHeader";
import { ChatSidebar } from "./chat/ChatSidebar";
import { ChatThread } from "./chat/ChatThread";
import { composeChatRows, withLoadingStatus } from "./chat/chat-rows";

function showConversation(id: string | null): void {
  conversationActions.open(id).catch((error: unknown) => {
    console.warn("[chat] failed to mark as read:", error);
  });
}

/** One thread at a time, with the chats list behind it. */
export function ChatScreen() {
  const insets = useSafeAreaInsets();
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

  const loading = sendingLoadingRow(view, sends);
  // One playful line per thinking phase, not a new one per frame.
  const thinkingPhase = loading.status === DISPLAY_STATE.THINKING;
  const [thinkingLine, setThinkingLine] = useState(() =>
    getRandomThinkingMessage(),
  );
  useEffect(() => {
    if (thinkingPhase) setThinkingLine(getRandomThinkingMessage());
  }, [thinkingPhase]);
  const statusText = loading.visible
    ? (loading.progress?.message ??
      (loading.status === DISPLAY_STATE.THINKING
        ? thinkingLine
        : DISPLAY_STATUS_TEXT[loading.status]))
    : null;

  // Work goes on in the background now: the moment being told when it is done is worth something.
  const isWorking = view.display === DISPLAY_STATE.WORKING;
  useEffect(() => {
    if (!isWorking) return;
    offerWhileWorking().catch((error: unknown) =>
      console.warn("[notifications] could not be offered:", error),
    );
  }, [isWorking]);

  const rows = withLoadingStatus(
    composeChatRows(view, sends, new Date()),
    statusText,
  );

  const title = useConversationListStore(
    ({ conversations }) =>
      conversations.find(({ id }) => id === activeId)?.title ?? null,
  );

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
    setDraft(action);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const handleNewChat = () => {
    Keyboard.dismiss();
    showConversation(null);
    setDrawerOpen(false);
    setDraft("");
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const handleSelectChat = (id: string) => {
    Keyboard.dismiss();
    showConversation(id);
    setDrawerOpen(false);
    setDraft("");
  };

  if (!session) return null;

  const isNewChat = activeId === null;
  const loadingConversation =
    !isNewChat && rows.length === 0 && opened.isLoading;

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
        />
      }
    >
      <View style={styles.root} testID="chat-screen">
        <ChatThread
          rows={rows}
          topInset={insets.top}
          bottomInset={insets.bottom}
          emptyMode={loadingConversation ? "loading" : "new"}
          draft={draft}
          onChangeDraft={setDraft}
          onSend={handleSend}
          onStop={handleStop}
          onRetry={handleRetry}
          onFollowUp={handleFollowUp}
          onSuggestion={setDraft}
          busy={loading.visible || view.display !== DISPLAY_STATE.IDLE}
          inputRef={inputRef}
        />
        <ChatHeader
          title={title}
          topInset={insets.top}
          onOpenSidebar={() => setDrawerOpen(true)}
          onNewChat={handleNewChat}
        />
      </View>
    </ChatDrawer>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
});

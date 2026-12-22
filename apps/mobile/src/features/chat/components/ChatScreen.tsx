import {
  DISPLAY_STATE,
  DISPLAY_STATUS_TEXT,
  sendingLoadingRow,
} from "@gaia/shared/conversation";
import { getRandomThinkingMessage } from "@gaia/shared/utils";
import { useRouter } from "expo-router";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { TextInput } from "react-native";
import { Keyboard, StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { signOut } from "@/features/auth/auth-store";
import { useConversationListStore } from "@/features/chat/chat-stores";
import {
  conversationActions,
  useConversationListSync,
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
import { useSessionStore } from "@/lib/session";
import { haptics } from "@/ui/haptics";
import { colors } from "@/ui/theme";
import { ChatHeader } from "./chat/ChatHeader";
import { ChatSidebar } from "./chat/ChatSidebar";
import { ChatThread } from "./chat/ChatThread";
import { composeChatRows, withLoadingStatus } from "./chat/chat-rows";

function showConversation(id: string | null): void {
  conversationActions.open(id).catch((error: unknown) => {
    console.warn("[chat] failed to mark as read:", error);
  });
}

/**
 * The whole chat experience: one thread at a time, a glass slide-over history
 * drawer, floating chrome and the Liquid Glass composer. Selecting a chat or
 * starting a new one swaps the active conversation id in place.
 */
export function ChatScreen() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const session = useSessionStore((state) => state.session);
  const activeId = useConversationListStore(
    (state) => state.activeConversationId,
  );
  const conversations = useConversationListStore(
    (state) => state.conversations,
  );
  const [drawerOpen, setDrawerOpen] = useState(false);
  const draft = useDraftStore((state) => state.draft);
  const setDraft = useDraftStore((state) => state.setDraft);
  const inputRef = useRef<TextInput>(null);

  useConversationListSync();
  const opened = useOpenedConversationSync(activeId);

  useOpenConversation(activeId);
  const { view, sends } = useLiveConversation(activeId);

  const loading = useMemo(() => sendingLoadingRow(view, sends), [view, sends]);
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

  const rows = useMemo(() => {
    const base = composeChatRows(view, sends, new Date());
    return withLoadingStatus(base, statusText);
  }, [statusText, sends, view]);

  const activeConversation = conversations.find(
    (conversation) => conversation.id === activeId,
  );
  const title = activeId ? (activeConversation?.title ?? null) : null;

  const handleSend = useCallback(() => {
    const text = draft.trim();
    if (!text) return;
    setDraft("");
    sendMessage(activeId, text);
  }, [activeId, draft, setDraft]);

  const handleStop = useCallback(() => {
    if (!activeId) return;
    void stopConversation(activeId).catch((error: unknown) => {
      console.warn("[chat] stop failed:", error);
    });
  }, [activeId]);

  const handleRetry = useCallback(
    (rowId: string) => {
      if (!activeId) return;
      void retryMessage(activeId, rowId).catch((error: unknown) => {
        console.warn("[chat] retry failed:", error);
      });
    },
    [activeId],
  );

  const handleFollowUp = useCallback(
    (action: string) => {
      setDraft(action);
      requestAnimationFrame(() => inputRef.current?.focus());
    },
    [setDraft],
  );

  const handleNewChat = useCallback(() => {
    Keyboard.dismiss();
    showConversation(null);
    setDrawerOpen(false);
    setDraft("");
    requestAnimationFrame(() => inputRef.current?.focus());
  }, [setDraft]);

  const handleSelectChat = useCallback(
    (id: string) => {
      Keyboard.dismiss();
      showConversation(id);
      setDrawerOpen(false);
      setDraft("");
    },
    [setDraft],
  );

  const handleSignOut = useCallback(() => {
    setDrawerOpen(false);
    void signOut().then(() => router.replace("/login"));
  }, [router]);

  if (!session) return null;

  const isNewChat = activeId === null;
  const loadingConversation =
    !isNewChat && rows.length === 0 && opened.isLoading;

  return (
    <View style={styles.root} testID="chat-screen">
      <ChatThread
        rows={rows}
        topInset={insets.top}
        bottomInset={insets.bottom}
        emptyMode={isNewChat ? "new" : loadingConversation ? "loading" : "new"}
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
        title={isNewChat ? null : (title ?? "New chat")}
        topInset={insets.top}
        onOpenSidebar={() => {
          haptics.tap();
          Keyboard.dismiss();
          setDrawerOpen(true);
        }}
        onNewChat={handleNewChat}
      />
      <ChatSidebar
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        conversations={conversations}
        activeId={activeId}
        onSelectChat={handleSelectChat}
        onNewChat={handleNewChat}
        user={session.user}
        onSignOut={handleSignOut}
        onOpenSettings={() => {
          Keyboard.dismiss();
          setDrawerOpen(false);
          router.push("/settings");
        }}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
});

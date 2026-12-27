import type { ApprovalRequestData } from "@gaia/shared/chat/approvals";
import { copyText } from "@gaia/shared/conversation";
import { FlashList, type FlashListRef } from "@shopify/flash-list";
import type { RefObject } from "react";
import { useRef } from "react";
import { ActivityIndicator, Text, View } from "react-native";
import { ArrowDown02Icon } from "@/components/icons";
import { PlanNotice } from "@/features/billing/PlanNotice";
import type { Decide } from "@/features/chat/gaia/asks";
import { WorkingRow } from "@/features/chat/gaia/WorkingRow";
import { useFollowEnd } from "@/features/chat/hooks/useFollowEnd";
import { useMessageMenu } from "@/features/chat/hooks/useMessageMenu";
import { NewChatPage } from "@/features/chat/new-chat/NewChatPage";
import type { NewChat } from "@/features/chat/new-chat/useNewChat";
import { TemporaryChatOver } from "@/features/chat/temporary/TemporaryChatOver";
import type { TemporaryStage } from "@/features/chat/temporary/useTemporaryStage";
import { GaiaNote } from "@/features/mascot/notes/GaiaNote";
import { failureNote } from "@/features/mascot/notes/notes";
import {
  FloatingFooter,
  type FooterSpace,
  FooterSpacer,
} from "@/ui/FloatingFooter";
import { useHeaderSpace } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import type { TextInputRef } from "@/ui/SearchField";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { AiMessage } from "./AiMessage";
import { Composer } from "./Composer";
import type { ChatListRow } from "./chat-rows";
import type { EmptyChat } from "./empty-chat";
import { UserBubble } from "./UserBubble";

export interface ChatThreadProps {
  rows: readonly ChatListRow[];
  emptyMode: EmptyChat;
  /** Why its messages did not come. */
  failure?: unknown;
  onReload: () => void;
  draft: string;
  onChangeDraft: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  onRetry: (rowId: string) => void;
  onFollowUp: (action: string) => void;
  onSuggestion: (text: string) => void;
  busy: boolean;
  inputRef: RefObject<TextInputRef | null>;
  asks: readonly ApprovalRequestData[];
  onDecide: Decide;
}

/** The scrolling thread, new-chat hero, jump-to-bottom pill and glass composer. */
export function ChatThread({
  rows,
  emptyMode,
  failure,
  onReload,
  draft,
  onChangeDraft,
  onSend,
  onStop,
  onRetry,
  onFollowUp,
  onSuggestion,
  busy,
  inputRef,
  asks,
  onDecide,
  footerSpace,
  newChat,
  temporary,
  onNewChat,
}: ChatThreadProps & {
  footerSpace: FooterSpace;
  newChat: NewChat;
  temporary?: TemporaryStage;
  onNewChat: () => void;
}) {
  const colors = useColors();
  const styles = useStyles();
  const focusComposer = () => inputRef.current?.focus();
  const onHold = useMessageMenu(focusComposer);
  const listRef = useRef<FlashListRef<ChatListRow>>(null);
  const { scrollProps, hasLeft, goToEnd } = useFollowEnd(listRef, rows);
  const topPadding = useHeaderSpace();

  const handleSend = () => {
    onSend();
    setTimeout(goToEnd, 40);
  };

  const handleSuggestion = (text: string) => {
    onSuggestion(text);
    requestAnimationFrame(() => {
      inputRef.current?.focus();
      goToEnd();
    });
  };

  const renderItem = ({ item }: { item: ChatListRow }) => {
    switch (item.type) {
      case "day":
        return (
          <View style={styles.dayRow}>
            <Text style={styles.dayLabel}>{item.label}</Text>
          </View>
        );
      case "system":
        return (
          <View style={styles.systemRow}>
            <Text style={styles.systemLabel} numberOfLines={2}>
              {item.label}
            </Text>
          </View>
        );
      case "pending":
        return (
          <UserBubble
            testID={`user-message-${item.id}`}
            text={item.text}
            files={item.files}
            tool={item.tool}
            withPrev={item.withPrev}
            withNext={item.withNext}
            pending={!item.failed}
            failed={item.failed}
            at={item.at}
            onRetry={() => onRetry(item.id)}
          />
        );
      case "user":
        return (
          <UserBubble
            testID={`user-message-${item.id}`}
            text={item.text}
            files={item.files}
            tool={item.tool}
            at={item.at}
            quote={item.quote}
            reaction={item.reaction}
            withPrev={item.withPrev}
            withNext={item.withNext}
            onHold={() =>
              onHold({
                id: item.id,
                text: item.text,
                role: "user",
                isPinned: item.pinned,
                onRetry: () => onRetry(item.id),
              })
            }
            onRetry={() => onRetry(item.id)}
          />
        );
      case "ai":
        return (
          <AiMessage
            testID={`ai-message-${item.id}`}
            withPrev={item.withPrev}
            withNext={item.withNext}
            onHold={() =>
              onHold({
                id: item.id,
                text: copyText(item.bubbles),
                role: "assistant",
                isPinned: item.pinned,
                onRetry: item.canRetry ? () => onRetry(item.id) : undefined,
              })
            }
            bubbles={item.bubbles}
            timeline={item.timeline}
            followUps={item.followUps}
            streaming={item.streaming}
            stopped={item.stopped}
            failureLine={item.failureLine}
            canRetry={item.canRetry}
            imageUrl={item.imageUrl}
            quote={item.quote}
            working={item.working}
            onRetry={() => onRetry(item.id)}
            onFollowUp={onFollowUp}
          />
        );
      case "loading":
        return <WorkingRow line={item.working} />;
      default:
        return null;
    }
  };

  const keyExtractor = (item: ChatListRow) => item.id;
  const getItemType = (item: ChatListRow) => item.type;

  const hasRows = rows.length > 0;

  return (
    <View style={styles.flex}>
      {emptyMode === "loading" && !hasRows ? (
        <View style={styles.center}>
          <ActivityIndicator color={colors.textMuted} />
        </View>
      ) : emptyMode === "failed" && !hasRows ? (
        <View style={styles.center}>
          <GaiaNote
            testID="chat-failed"
            {...failureNote(failure)}
            action={{ label: "Try again", onPress: onReload }}
          />
        </View>
      ) : hasRows ? (
        <FlashList
          ref={listRef}
          data={rows as ChatListRow[]}
          keyExtractor={keyExtractor}
          getItemType={getItemType}
          renderItem={renderItem}
          {...scrollProps}
          scrollEventThrottle={16}
          keyboardDismissMode="interactive"
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
          contentContainerStyle={{ paddingTop: topPadding }}
          ListFooterComponent={<FooterSpacer {...footerSpace} />}
          testID="chat-thread-list"
        />
      ) : (
        <NewChatPage
          chat={newChat}
          footerSpace={footerSpace}
          onSuggestion={handleSuggestion}
          temporary={temporary}
        />
      )}

      <FloatingFooter space={footerSpace}>
        {hasLeft && hasRows ? (
          <View style={styles.jumpWrap} pointerEvents="box-none">
            <GlassIconButton
              icon={ArrowDown02Icon}
              size={38}
              iconSize={18}
              onPress={goToEnd}
              accessibilityLabel="Scroll to latest message"
              testID="scroll-to-bottom"
            />
          </View>
        ) : null}
        {temporary?.isOver ? (
          <TemporaryChatOver onNewChat={onNewChat} />
        ) : (
          <>
            <PlanNotice />
            <Composer
              value={draft}
              onChangeText={onChangeDraft}
              onSend={handleSend}
              onStop={onStop}
              busy={busy}
              inputRef={inputRef}
              onCaretAt={hasRows ? undefined : newChat.onCaretAt}
              asks={asks}
              onDecide={onDecide}
            />
          </>
        )}
      </FloatingFooter>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  flex: { flex: 1 },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
  dayRow: {
    alignItems: "center",
    paddingTop: 10,
    paddingBottom: 2,
  },
  dayLabel: {
    color: colors.textMuted,
    fontFamily: fonts.medium,
    fontSize: 11.5,
    letterSpacing: 0.3,
  },
  systemRow: {
    alignItems: "center",
    paddingHorizontal: 28,
    paddingVertical: 6,
  },
  systemLabel: {
    color: colors.textMuted,
    fontFamily: fonts.medium,
    fontSize: 12,
    textAlign: "center",
  },
  jumpWrap: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: "100%",
    paddingBottom: 12,
    alignItems: "center",
  },
}));

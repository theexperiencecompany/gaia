import { copyText } from "@gaia/shared/conversation";
import { FlashList, type FlashListRef } from "@shopify/flash-list";
import type { RefObject } from "react";
import { useEffect, useRef, useState } from "react";
import {
  ActivityIndicator,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { ArrowDown02Icon } from "@/components/icons";
import { PlanNotice } from "@/features/billing/PlanNotice";
import { useMessageMenu } from "@/features/chat/hooks/useMessageMenu";
import {
  FloatingFooter,
  FooterSpacer,
  useFooterSpace,
} from "@/ui/FloatingFooter";
import { useHeaderSpace } from "@/ui/FloatingHeader";
import { GlassIconButton } from "@/ui/GlassIconButton";
import type { TextInputRef } from "@/ui/SearchField";
import { colors, fonts } from "@/ui/theme";
import { AiMessage } from "./AiMessage";
import { Composer } from "./Composer";
import type { ChatListRow } from "./chat-rows";
import { NewChatHero } from "./NewChatHero";
import { ThinkingRow } from "./ThinkingRow";
import { UserBubble } from "./UserBubble";

interface ChatThreadProps {
  rows: readonly ChatListRow[];
  emptyMode: "new" | "loading";
  draft: string;
  onChangeDraft: (text: string) => void;
  onSend: () => void;
  onStop: () => void;
  onRetry: (rowId: string) => void;
  onFollowUp: (action: string) => void;
  onSuggestion: (text: string) => void;
  busy: boolean;
  inputRef: RefObject<TextInputRef | null>;
}

const SCROLL_FOLLOW_GAP_MS = 70;
const AT_BOTTOM_THRESHOLD = 96;

/** The scrolling thread, new-chat hero, jump-to-bottom pill and glass composer. */
export function ChatThread({
  rows,
  emptyMode,
  draft,
  onChangeDraft,
  onSend,
  onStop,
  onRetry,
  onFollowUp,
  onSuggestion,
  busy,
  inputRef,
}: ChatThreadProps) {
  const focusComposer = () => inputRef.current?.focus();
  const onHold = useMessageMenu(focusComposer);
  const listRef = useRef<FlashListRef<ChatListRow>>(null);
  const atBottomRef = useRef(true);
  const lastFollowRef = useRef(0);
  const [showJump, setShowJump] = useState(false);
  const insets = useSafeAreaInsets();
  const topPadding = useHeaderSpace();
  const footerSpace = useFooterSpace();

  // Follow the stream: tokens grow the last row without changing list length,
  // so watch `rows`; throttled and only while parked at the bottom.
  useEffect(() => {
    if (!atBottomRef.current) return;
    const now = Date.now();
    const wait = Math.max(
      0,
      SCROLL_FOLLOW_GAP_MS - (now - lastFollowRef.current),
    );
    const timer = setTimeout(() => {
      lastFollowRef.current = Date.now();
      listRef.current?.scrollToEnd({ animated: false });
    }, wait);
    return () => clearTimeout(timer);
  }, [rows]);

  // The keyboard, or a growing message, takes room from the thread: stay at its end.
  const followEnd = () => {
    if (atBottomRef.current) listRef.current?.scrollToEnd({ animated: false });
  };

  const handleScroll = (event: NativeSyntheticEvent<NativeScrollEvent>) => {
    const { contentOffset, contentSize, layoutMeasurement } = event.nativeEvent;
    const distance =
      contentSize.height - contentOffset.y - layoutMeasurement.height;
    const atBottom = distance < AT_BOTTOM_THRESHOLD;
    if (atBottom === atBottomRef.current) return;
    atBottomRef.current = atBottom;
    setShowJump(!atBottom);
  };

  const handleSend = () => {
    atBottomRef.current = true;
    setShowJump(false);
    onSend();
    setTimeout(() => listRef.current?.scrollToEnd({ animated: true }), 40);
  };

  const handleSuggestion = (text: string) => {
    onSuggestion(text);
    requestAnimationFrame(() => {
      inputRef.current?.focus();
      setShowJump(false);
      atBottomRef.current = true;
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
            statusText={item.statusText}
            onRetry={() => onRetry(item.id)}
            onFollowUp={onFollowUp}
          />
        );
      case "loading":
        return <ThinkingRow text={item.text} />;
      default:
        return null;
    }
  };

  const keyExtractor = (item: ChatListRow) => item.id;
  const getItemType = (item: ChatListRow) => item.type;

  const hasRows = rows.length > 0;

  return (
    <View style={styles.flex}>
      {hasRows ? (
        <FlashList
          ref={listRef}
          data={rows as ChatListRow[]}
          keyExtractor={keyExtractor}
          getItemType={getItemType}
          renderItem={renderItem}
          onScroll={handleScroll}
          scrollEventThrottle={16}
          onContentSizeChange={followEnd}
          keyboardDismissMode="interactive"
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
          contentContainerStyle={{ paddingTop: topPadding }}
          ListFooterComponent={<FooterSpacer {...footerSpace} />}
          testID="chat-thread-list"
        />
      ) : (
        <View style={[styles.flex, { paddingTop: insets.top }]}>
          {emptyMode === "loading" ? (
            <View style={styles.center}>
              <ActivityIndicator color={colors.textMuted} />
            </View>
          ) : (
            <NewChatHero onSuggestion={handleSuggestion} />
          )}
          <FooterSpacer {...footerSpace} />
        </View>
      )}

      <FloatingFooter space={footerSpace}>
        {showJump && hasRows ? (
          <View style={styles.jumpWrap} pointerEvents="box-none">
            <GlassIconButton
              icon={ArrowDown02Icon}
              size={38}
              iconSize={18}
              onPress={() => {
                atBottomRef.current = true;
                setShowJump(false);
                listRef.current?.scrollToEnd({ animated: true });
              }}
              accessibilityLabel="Scroll to latest message"
              testID="scroll-to-bottom"
            />
          </View>
        ) : null}
        <PlanNotice />
        <Composer
          value={draft}
          onChangeText={onChangeDraft}
          onSend={handleSend}
          onStop={onStop}
          busy={busy}
          inputRef={inputRef}
        />
      </FloatingFooter>
    </View>
  );
}

const styles = StyleSheet.create({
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
});

import { FlashList } from "@shopify/flash-list";
import { Image } from "expo-image";
import { LinearGradient } from "expo-linear-gradient";
import { useState } from "react";
import {
  ActivityIndicator,
  Pressable,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { RaisedButton } from "@/components/card-kit/raised-button";
import { SidebarLeft01Icon } from "@/components/icons";
import { PlanNotice } from "@/features/billing/PlanNotice";
import { usePlan } from "@/features/billing/usePlan";
import { useConversationListStore } from "@/features/chat/chat-stores";
import { useConversationListSync } from "@/features/chat/conversation-sync";
import { useConversationMenu } from "@/features/chat/hooks/useConversationMenu";
import type { UserProfile } from "@/lib/session";
import { GlassIconButton } from "@/ui/GlassIconButton";
import { colors, fonts } from "@/ui/theme";
import { ConversationRow } from "./ConversationRow";
import { ConversationSearch } from "./ConversationSearch";
import { sidebarRows } from "./conversation-groups";
import { ProfileMenu } from "./ProfileMenu";
import { SectionRow } from "./SectionRow";

interface ChatSidebarProps {
  user: UserProfile;
  onSelectChat: (id: string) => void;
  onNewChat: () => void;
  onClose: () => void;
}

/** Every chat by name, newest first, with search above and the user and a new chat below. */
export function ChatSidebar({
  user,
  onSelectChat,
  onNewChat,
  onClose,
}: ChatSidebarProps) {
  const insets = useSafeAreaInsets();
  const conversations = useConversationListStore(
    (state) => state.conversations,
  );
  const activeId = useConversationListStore(
    (state) => state.activeConversationId,
  );
  const [query, setQuery] = useState<string | null>(null);
  const sync = useConversationListSync();
  const plan = usePlan();
  const menu = useConversationMenu();
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set());
  const rows = sidebarRows(conversations, closed, query ?? "");
  const toggleSection = (label: string) =>
    setClosed((current) => {
      const next = new Set(current);
      if (!next.delete(label)) next.add(label);
      return next;
    });

  return (
    <View style={[styles.root, { paddingTop: insets.top + 4 }]}>
      <View style={styles.top}>
        {query === null && (
          <Image
            source={require("@/assets/icons/gaia-wordmark.png")}
            style={styles.wordmark}
            contentFit="contain"
            contentPosition="left"
            accessibilityLabel="GAIA"
          />
        )}
        <ConversationSearch query={query} onChange={setQuery} />
        {query === null && (
          <GlassIconButton
            icon={SidebarLeft01Icon}
            accessibilityLabel="Close chats"
            testID="sidebar-close-button"
            onPress={onClose}
          />
        )}
      </View>
      <FlashList
        data={rows}
        extraData={activeId}
        testID="sidebar-chats"
        keyExtractor={({ key }) => key}
        getItemType={({ kind }) => kind}
        renderItem={({ item }) =>
          item.kind === "section" ? (
            <SectionRow
              label={item.label}
              isOpen={item.isOpen}
              onPress={() => toggleSection(item.label)}
            />
          ) : (
            <ConversationRow
              conversation={item.conversation}
              isActive={item.conversation.id === activeId}
              onPress={onSelectChat}
              onLongPress={menu.open}
            />
          )
        }
        ListEmptyComponent={
          // Their plan does not open the chats: not a failure, and trying again changes nothing.
          sync.isRefused && plan.needsAttention ? (
            <View style={styles.plan}>
              <PlanNotice />
            </View>
          ) : (
            <ListNote
              isLoading={sync.isLoading || (sync.isRefused && plan.isLoading)}
              hasFailed={sync.hasFailed}
              isSearching={!!query}
              onRetry={() => {
                if (sync.isRefused) void plan.refetch();
                sync.refresh();
              }}
            />
          )
        }
        onRefresh={sync.refresh}
        refreshing={sync.isRefreshing}
        onEndReached={sync.loadMore}
        onEndReachedThreshold={0.6}
        keyboardShouldPersistTaps="handled"
        keyboardDismissMode="on-drag"
        showsVerticalScrollIndicator={false}
        contentContainerStyle={{ paddingBottom: insets.bottom + 84 }}
      />
      <View
        pointerEvents="box-none"
        style={[styles.bottom, { paddingBottom: Math.max(insets.bottom, 16) }]}
      >
        <LinearGradient
          pointerEvents="none"
          colors={["rgba(17,17,17,0)", colors.bg]}
          locations={[0, 0.55]}
          style={StyleSheet.absoluteFill}
        />
        <ProfileMenu user={user} />
        <RaisedButton
          testID="sidebar-new-chat"
          label="New chat"
          onPress={onNewChat}
        />
      </View>
      {menu.sheet}
    </View>
  );
}

interface ListNoteProps {
  isLoading: boolean;
  hasFailed: boolean;
  isSearching: boolean;
  onRetry: () => void;
}

/** What stands where the chats would be. */
function ListNote({
  isLoading,
  hasFailed,
  isSearching,
  onRetry,
}: ListNoteProps) {
  if (isSearching) return <Text style={styles.note}>No chats found</Text>;
  if (isLoading)
    return <ActivityIndicator style={styles.note} color={colors.textMuted} />;
  if (hasFailed)
    return (
      <Pressable accessibilityRole="button" onPress={onRetry}>
        <Text style={styles.note}>
          Couldn't load your chats. Tap to try again.
        </Text>
      </Pressable>
    );
  return <Text style={styles.note}>Your chats will show up here</Text>;
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  top: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingHorizontal: 16,
    paddingBottom: 12,
  },
  wordmark: { flex: 1, height: 30 },
  note: {
    paddingHorizontal: 20,
    paddingTop: 24,
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 15,
  },
  plan: { paddingHorizontal: 12, paddingTop: 16 },
  bottom: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    paddingHorizontal: 16,
    paddingTop: 48,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
  },
});

import type { ConversationRecord } from "@gaia/shared/conversation/live";
import { Pressable, Text, View } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";

interface ConversationRowProps {
  conversation: ConversationRecord;
  isActive: boolean;
  onPress: (id: string) => void;
  onLongPress: (conversation: ConversationRecord) => void;
}

/** A chat by its name; a dot says it is unread, or waiting for an answer. */
export function ConversationRow({
  conversation,
  isActive,
  onPress,
  onLongPress,
}: ConversationRowProps) {
  const colors = useColors();
  const styles = useStyles();
  const { id, title, isUnread, awaitingApproval } = conversation;
  const dot = awaitingApproval
    ? colors.warning
    : isUnread
      ? colors.accent
      : null;
  return (
    <Pressable
      testID={`sidebar-chat-${id}`}
      accessibilityRole="button"
      accessibilityState={{ selected: isActive }}
      accessibilityHint="Hold for more options"
      onPress={() => onPress(id)}
      onLongPress={() => {
        haptics.medium();
        onLongPress(conversation);
      }}
      style={({ pressed }) => [
        styles.row,
        (isActive || pressed) && styles.filled,
      ]}
    >
      <Text
        style={[
          styles.title,
          isActive && styles.open,
          dot !== null && styles.unread,
        ]}
        numberOfLines={1}
      >
        {title}
      </Text>
      {dot && (
        <View
          accessibilityLabel={awaitingApproval ? "Needs your answer" : "Unread"}
          style={[styles.dot, { backgroundColor: dot }]}
        />
      )}
    </Pressable>
  );
}

const useStyles = themedStyles((colors) => ({
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    height: 44,
    marginHorizontal: 8,
    paddingHorizontal: 12,
    borderRadius: 14,
  },
  filled: { backgroundColor: colors.surface },
  title: {
    flex: 1,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 16,
  },
  unread: { color: colors.text, fontFamily: fonts.semibold },
  open: { color: colors.text },
  dot: { width: 8, height: 8, borderRadius: 4 },
}));

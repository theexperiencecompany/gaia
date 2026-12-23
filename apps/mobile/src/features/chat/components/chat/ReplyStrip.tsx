import type { ReplyToMessageData } from "@gaia/shared/api/generated";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { Cancel01Icon } from "@/components/icons";
import { colors, fonts } from "@/ui/theme";

interface ReplyStripProps {
  replyTo: ReplyToMessageData;
  onClear: () => void;
}

/** The message being replied to, over the composer's text. */
export function ReplyStrip({ replyTo, onClear }: ReplyStripProps) {
  return (
    <View style={styles.root}>
      <View style={styles.words}>
        <Text style={styles.who}>
          Replying to {replyTo.role === "user" ? "yourself" : "GAIA"}
        </Text>
        <Text style={styles.quote} numberOfLines={1}>
          {replyTo.content}
        </Text>
      </View>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel="Stop replying"
        hitSlop={12}
        onPress={onClear}
      >
        <Cancel01Icon size={16} color={colors.textSecondary} />
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    paddingLeft: 18,
    paddingRight: 18,
    paddingTop: 12,
  },
  words: { flex: 1, gap: 2 },
  who: { color: colors.accent, fontFamily: fonts.semibold, fontSize: 12 },
  quote: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
});

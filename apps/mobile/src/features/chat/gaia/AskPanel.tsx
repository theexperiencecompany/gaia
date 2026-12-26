import { Text, View } from "react-native";
import { MainButton } from "@/ui/MainButton";
import { fonts, themedStyles } from "@/ui/theme";
import type { AskWords } from "./asks";

interface AskPanelProps {
  words: AskWords;
  /** How many more wait after this one. */
  more: number;
  isSending: boolean;
  onYes: () => void;
  onNo: () => void;
}

/** GAIA's question in the message box, with its two answers. */
export function AskPanel({
  words,
  more,
  isSending,
  onYes,
  onNo,
}: AskPanelProps) {
  const styles = useStyles();
  const { question, detail, yes } = words;
  return (
    <View testID="ask-panel" style={styles.panel}>
      <Text
        testID="ask-question"
        accessibilityRole="header"
        style={styles.question}
      >
        {question}
      </Text>
      {detail ? <Text style={styles.detail}>{detail}</Text> : null}
      <View style={styles.answers}>
        <View style={styles.answer}>
          <MainButton
            testID="ask-no"
            label="No"
            tone="quiet"
            isCompact
            isDisabled={isSending}
            onPress={onNo}
          />
        </View>
        <View style={styles.answer}>
          <MainButton
            testID="ask-yes"
            label={yes}
            isCompact
            isDisabled={isSending}
            onPress={onYes}
          />
        </View>
      </View>
      {more > 0 ? (
        <Text testID="ask-more" style={styles.more}>
          {`${more} more after this`}
        </Text>
      ) : null}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  // GAIA leans over the box's top edge, half of it inside.
  panel: { paddingTop: 54, paddingHorizontal: 14 },
  question: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 19,
    lineHeight: 25,
    textAlign: "center",
  },
  detail: {
    marginTop: 3,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 15,
    lineHeight: 20,
    textAlign: "center",
  },
  answers: { flexDirection: "row", gap: 9, marginTop: 16 },
  answer: { flex: 1 },
  more: {
    marginTop: 10,
    color: colors.textMuted,
    fontFamily: fonts.medium,
    fontSize: 13,
    textAlign: "center",
  },
}));

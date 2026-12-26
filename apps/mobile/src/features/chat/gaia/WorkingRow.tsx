import { Text, View } from "react-native";
import Animated, { FadeIn } from "react-native-reanimated";
import { SweptText } from "@/ui/SweptText";
import { fonts, layout, themedStyles } from "@/ui/theme";
import { GaiaSlot, SLOT_SIZES } from "./slots";

/** What GAIA is doing now, in words. */
export interface WorkingLine {
  text: string;
  /** Where it does it, such as the app it is in. */
  detail: string | null;
  /** Said under it when it takes long. */
  note: string | null;
}

/** The live step, with GAIA itself beside it. */
export function WorkingRow({ line }: { line: WorkingLine }) {
  const styles = useStyles();
  return (
    <View
      testID="working-row"
      accessibilityLiveRegion="polite"
      style={styles.row}
    >
      <GaiaSlot name="work" />
      <View style={styles.words}>
        <SweptText style={styles.text} numberOfLines={1}>
          {line.text}
        </SweptText>
        {line.detail ? (
          <Text style={styles.detail} numberOfLines={1}>
            {line.detail}
          </Text>
        ) : null}
        {line.note ? (
          <Animated.View entering={FadeIn}>
            <Text style={styles.note}>{line.note}</Text>
          </Animated.View>
        ) : null}
      </View>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  row: {
    flexDirection: "row",
    gap: 14,
    paddingHorizontal: layout.gutter,
    paddingVertical: 6,
  },
  words: { flex: 1, minHeight: SLOT_SIZES.work, justifyContent: "center" },
  text: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 17,
    lineHeight: 23,
  },
  detail: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 14,
    lineHeight: 19,
  },
  note: {
    marginTop: 6,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 14,
    lineHeight: 19,
  },
}));

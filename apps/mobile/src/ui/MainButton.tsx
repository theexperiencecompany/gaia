import { Pressable, Text } from "react-native";
import { haptics } from "./haptics";
import { fonts, themedStyles } from "./theme";

interface MainButtonProps {
  label: string;
  onPress: () => void;
  testID?: string;
  isDisabled?: boolean;
  /** Said quietly at its far end, such as how many are picked. */
  detail?: string;
  /** As wide as its words, for a corner. */
  isCompact?: boolean;
  /** Quiet for the other answer beside it. */
  tone?: "main" | "quiet";
}

/** The one main button of a screen: a flat pill, white in the dark and black in the light. */
export function MainButton({
  label,
  onPress,
  testID,
  isDisabled = false,
  detail,
  isCompact = false,
  tone = "main",
}: MainButtonProps) {
  const styles = useStyles();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityState={{ disabled: isDisabled }}
      disabled={isDisabled}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        styles.button,
        tone === "quiet" && styles.quiet,
        isCompact && styles.compact,
        isDisabled && styles.disabled,
        pressed && styles.pressed,
      ]}
    >
      <Text
        style={[
          styles.label,
          isCompact && styles.compactLabel,
          tone === "quiet" && styles.quietLabel,
        ]}
        maxFontSizeMultiplier={1.4}
      >
        {label}
      </Text>
      {detail ? (
        <Text style={styles.detail} testID="main-button-detail">
          {detail}
        </Text>
      ) : null}
    </Pressable>
  );
}

const useStyles = themedStyles((colors) => ({
  button: {
    minHeight: 56,
    borderRadius: 28,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 24,
    backgroundColor: colors.contrast,
  },
  compact: { minHeight: 44, borderRadius: 22, paddingHorizontal: 20 },
  quiet: { backgroundColor: colors.surfaceStrong },
  quietLabel: { color: colors.text },
  disabled: { opacity: 0.3 },
  pressed: { transform: [{ scale: 0.975 }] },
  label: { color: colors.onContrast, fontFamily: fonts.semibold, fontSize: 17 },
  compactLabel: { fontSize: 16 },
  detail: {
    position: "absolute",
    right: 22,
    color: colors.onContrast,
    opacity: 0.6,
    fontFamily: fonts.medium,
    fontSize: 13,
    fontVariant: ["tabular-nums"],
  },
}));

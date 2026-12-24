import { LinearGradient } from "expo-linear-gradient";
import { Pressable, StyleSheet, Text } from "react-native";
import { ThinkingDots } from "@/features/chat/components/chat/ThinkingRow";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";

interface RaisedButtonProps {
  label: string;
  onPress: () => void;
  testID?: string;
  /** Fills the message box's place at the end of a thread, corners and all. */
  isWide?: boolean;
  /** What the press started is still under way; its dots stand in for the words. */
  isBusy?: boolean;
  /** Said quietly at its far end, such as how many picks are left. */
  detail?: string;
}

const ACCENT = "#00bbff";

/** The web's raised button: the accent lit from above, with a bright top edge. */
export function RaisedButton({
  label,
  onPress,
  testID,
  isWide = false,
  isBusy = false,
  detail,
}: RaisedButtonProps) {
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={detail ? `${label}, ${detail}` : label}
      accessibilityState={{ busy: isBusy }}
      disabled={isBusy}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        styles.button,
        isWide && styles.wide,
        pressed && { transform: [{ scale: 0.96 }] },
      ]}
    >
      <LinearGradient
        colors={["rgba(255,255,255,0.3)", "rgba(255,255,255,0)"]}
        style={[
          StyleSheet.absoluteFill,
          styles.shine,
          isWide && styles.wideShine,
        ]}
      />
      {isBusy ? (
        <ThinkingDots color="#000000" />
      ) : (
        <Text style={[styles.label, isWide && styles.wideLabel]}>{label}</Text>
      )}
      {detail ? (
        <Text style={styles.detail} testID="raised-button-detail">
          {detail}
        </Text>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: {
    minHeight: 44,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 20,
    borderRadius: 14,
    borderCurve: "continuous",
    backgroundColor: ACCENT,
    borderWidth: 1,
    borderColor: "rgba(0,187,255,0.5)",
    boxShadow: "0 4px 5px rgba(0,187,255,0.2)",
  },
  shine: {
    borderRadius: 13,
    borderCurve: "continuous",
    borderTopWidth: 1,
    borderTopColor: "rgba(255,255,255,0.6)",
  },
  wide: { minHeight: 56, borderRadius: 28, paddingVertical: 14 },
  wideShine: { borderRadius: 27 },
  wideLabel: { fontSize: 17 },
  detail: {
    position: "absolute",
    right: 22,
    color: "rgba(0,0,0,0.62)",
    fontFamily: fonts.medium,
    fontSize: 14,
    fontVariant: ["tabular-nums"],
  },
  label: {
    color: "#000000",
    fontFamily: fonts.semibold,
    fontSize: 15,
    textAlign: "center",
  },
});

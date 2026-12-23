import { ActivityIndicator, Pressable, StyleSheet, Text } from "react-native";
import { haptics } from "@/ui/haptics";
import { colors, fonts, radii } from "@/ui/theme";

interface OnboardingButtonProps {
  label: string;
  onPress: () => void;
  isQuiet?: boolean;
  isDisabled?: boolean;
  isBusy?: boolean;
  testID?: string;
}

/** A full-width button at the bottom of a step; the quiet one is the way out. */
export function OnboardingButton({
  label,
  onPress,
  isQuiet = false,
  isDisabled = false,
  isBusy = false,
  testID,
}: OnboardingButtonProps) {
  const ink = isQuiet ? colors.text : "#000000";
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: isDisabled || isBusy, busy: isBusy }}
      disabled={isDisabled || isBusy}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        styles.button,
        { backgroundColor: isQuiet ? colors.surface : colors.accent },
        isDisabled && styles.disabled,
        pressed && styles.pressed,
      ]}
    >
      {isBusy ? (
        <ActivityIndicator color={ink} />
      ) : (
        <Text style={[styles.label, { color: ink }]}>{label}</Text>
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: {
    minHeight: 50,
    borderRadius: radii.md,
    borderCurve: "continuous",
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 20,
    paddingVertical: 12,
  },
  disabled: { opacity: 0.4 },
  pressed: { transform: [{ scale: 0.98 }] },
  label: { fontFamily: fonts.semibold, fontSize: 16, textAlign: "center" },
});

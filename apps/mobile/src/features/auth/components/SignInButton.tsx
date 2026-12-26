import type { ReactNode } from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts, useColors } from "@/ui/theme";

interface SignInButtonProps {
  label: string;
  icon: ReactNode;
  onPress: () => void;
  testID: string;
  /** Apple's guidelines ask for a white button on a dark screen. */
  tone?: "light" | "dark";
  busy?: boolean;
  disabled?: boolean;
}

/** One full-width way to sign in: a mark and a label, centred together. */
export function SignInButton({
  label,
  icon,
  onPress,
  testID,
  tone = "dark",
  busy = false,
  disabled = false,
}: SignInButtonProps) {
  const colors = useColors();
  const labelColor = tone === "light" ? "#000000" : colors.text;
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ busy, disabled }}
      disabled={disabled}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        styles.button,
        tone === "light" ? styles.light : styles.dark,
        disabled && !busy && styles.disabled,
        pressed && styles.pressed,
      ]}
    >
      {busy ? <ActivityIndicator size="small" color={labelColor} /> : icon}
      <Text style={[styles.label, { color: labelColor }]}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: {
    height: 54,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 10,
    borderRadius: 16,
    borderCurve: "continuous",
  },
  light: { backgroundColor: "#ffffff" },
  dark: { backgroundColor: "rgba(24,24,27,0.82)" },
  disabled: { opacity: 0.45 },
  pressed: { opacity: 0.85, transform: [{ scale: 0.985 }] },
  label: { fontFamily: fonts.semibold, fontSize: 17, letterSpacing: -0.2 },
});

import { LinearGradient } from "expo-linear-gradient";
import { Pressable, StyleSheet, Text } from "react-native";
import { haptics } from "@/ui/haptics";
import { fonts } from "@/ui/theme";

interface RaisedButtonProps {
  label: string;
  onPress: () => void;
  testID?: string;
}

const ACCENT = "#00bbff";

/** The web's raised button: the accent lit from above, with a bright top edge. */
export function RaisedButton({ label, onPress, testID }: RaisedButtonProps) {
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        styles.button,
        pressed && { transform: [{ scale: 0.96 }] },
      ]}
    >
      <LinearGradient
        colors={["rgba(255,255,255,0.3)", "rgba(255,255,255,0)"]}
        style={[StyleSheet.absoluteFill, styles.shine]}
      />
      <Text style={styles.label}>{label}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  button: {
    height: 44,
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
  label: { color: "#000000", fontFamily: fonts.semibold, fontSize: 15 },
});

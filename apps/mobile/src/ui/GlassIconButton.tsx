import { SymbolView, type SymbolViewProps } from "expo-symbols";
import { Pressable, StyleSheet } from "react-native";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { colors } from "@/ui/theme";

interface GlassIconButtonProps {
  icon: SymbolViewProps["name"];
  onPress: () => void;
  accessibilityLabel: string;
  testID?: string;
  size?: number;
  iconSize?: number;
  tintColor?: string;
  glassStyle?: "regular" | "clear";
}

/** Circular Liquid Glass button with an SF Symbol, used for the chat chrome. */
export function GlassIconButton({
  icon,
  onPress,
  accessibilityLabel,
  testID,
  size = 44,
  iconSize = 18,
  tintColor = colors.text,
  glassStyle = "regular",
}: GlassIconButtonProps) {
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      hitSlop={8}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => [
        { borderRadius: size / 2 },
        pressed && styles.pressed,
      ]}
    >
      <GlassSurface
        glassStyle={glassStyle}
        interactive
        style={[
          styles.surface,
          { width: size, height: size, borderRadius: size / 2 },
        ]}
      >
        <SymbolView
          name={icon}
          size={iconSize}
          tintColor={tintColor}
          weight="semibold"
        />
      </GlassSurface>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  surface: {
    alignItems: "center",
    justifyContent: "center",
    overflow: "hidden",
  },
  pressed: { opacity: 0.84, transform: [{ scale: 0.96 }] },
});

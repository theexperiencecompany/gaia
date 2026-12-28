import type { ComponentType } from "react";
import { Pressable } from "react-native";
import { GlassSurface } from "@/ui/glass";
import { haptics } from "@/ui/haptics";
import { useColors } from "@/ui/theme";

interface GlassIconButtonProps {
  icon: ComponentType<{ width?: number; height?: number; color?: string }>;
  onPress: () => void;
  accessibilityLabel: string;
  testID?: string;
  size?: number;
  iconSize?: number;
  /** What the button turns on is on. */
  isOn?: boolean;
}

/** A round glass button holding one icon. */
export function GlassIconButton({
  icon: Icon,
  onPress,
  accessibilityLabel,
  testID,
  size = 44,
  iconSize = 20,
  isOn,
}: GlassIconButtonProps) {
  const colors = useColors();
  return (
    <Pressable
      testID={testID}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={isOn === undefined ? undefined : { selected: isOn }}
      hitSlop={8}
      onPress={() => {
        haptics.tap();
        onPress();
      }}
      style={({ pressed }) => ({ opacity: pressed ? 0.8 : 1 })}
    >
      <GlassSurface
        interactive
        style={{
          width: size,
          height: size,
          borderRadius: size / 2,
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <Icon
          width={iconSize}
          height={iconSize}
          color={isOn ? colors.accent : colors.text}
        />
      </GlassSurface>
    </Pressable>
  );
}

import { ChevronDown } from "@gaia/shared/cards/brand-icons";
import { useEffect } from "react";
import { Pressable, StyleSheet, Text } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

interface SectionRowProps {
  label: string;
  isOpen: boolean;
  onPress: () => void;
}

/** A section's name; pressing it folds its chats away. */
export function SectionRow({ label, isOpen, onPress }: SectionRowProps) {
  const turn = useSharedValue(isOpen ? 0 : -90);
  useEffect(() => {
    turn.value = withTiming(isOpen ? 0 : -90, { duration: 180 });
  }, [isOpen, turn]);
  const arrow = useAnimatedStyle(() => ({
    transform: [{ rotate: `${turn.value}deg` }],
  }));
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{ expanded: isOpen }}
      onPress={() => {
        haptics.selection();
        onPress();
      }}
      style={({ pressed }) => [styles.row, pressed && { opacity: 0.6 }]}
    >
      <Text style={styles.label}>{label}</Text>
      <Animated.View style={arrow}>
        <ChevronDown width={16} height={16} color={colors.textMuted} />
      </Animated.View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  row: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 20,
    paddingTop: 26,
    paddingBottom: 8,
  },
  label: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 17,
    letterSpacing: -0.3,
  },
});

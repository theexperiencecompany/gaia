import { ChevronDown } from "@gaia/shared/cards/brand-icons";
import { useEffect } from "react";
import { Pressable, Text, View } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { CheckmarkCircle02Icon } from "@/components/icons";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { Unfold } from "@/ui/Unfold";
import { FIRST_STEPS, type FirstStep } from "./first-steps";

const SPRING = { mass: 1, stiffness: 260, damping: 33 };

interface FirstStepsBarProps {
  steps: readonly FirstStep[];
  isOpen: boolean;
  onToggle: () => void;
  onStep: (key: FirstStep["key"]) => void;
}

/** What to do first, as one quiet bar with its progress; tapped, it opens to the steps. */
export function FirstStepsBar({
  steps,
  isOpen,
  onToggle,
  onStep,
}: FirstStepsBarProps) {
  const styles = useStyles();
  const colors = useColors();
  const turned = useSharedValue(0);
  useEffect(() => {
    turned.set(withSpring(isOpen ? 1 : 0, SPRING));
  }, [turned, isOpen]);
  const arrow = useAnimatedStyle(() => ({
    transform: [{ rotate: `${turned.get() * 180}deg` }],
  }));
  const count = `${steps.filter(({ done }) => done).length} of ${steps.length}`;
  return (
    <View testID="first-steps" style={styles.bar}>
      <Pressable
        testID="first-steps-toggle"
        accessibilityRole="button"
        accessibilityLabel={`First steps, ${count}`}
        accessibilityState={{ expanded: isOpen }}
        onPress={() => {
          haptics.tap();
          onToggle();
        }}
        style={styles.head}
      >
        <Text style={styles.name} maxFontSizeMultiplier={1.3}>
          First steps
        </Text>
        <View style={styles.progress}>
          {steps.map(({ key, done }) => (
            <View key={key} style={[styles.part, done && styles.partDone]} />
          ))}
        </View>
        <Text style={styles.count} maxFontSizeMultiplier={1.3}>
          {count}
        </Text>
        <Animated.View style={arrow}>
          <ChevronDown width={17} height={17} color={colors.textMuted} />
        </Animated.View>
      </Pressable>
      <Unfold isOpen={isOpen} isReady>
        <View style={styles.steps}>
          {steps.map(({ key, done }) => {
            const { title, line, icon } = FIRST_STEPS[key];
            const Icon = done ? CheckmarkCircle02Icon : icon;
            return (
              <Pressable
                key={key}
                testID={`first-step-${key}`}
                accessibilityRole="button"
                accessibilityLabel={`${title}, ${done ? "done" : line}`}
                onPress={() => {
                  haptics.selection();
                  onStep(key);
                }}
                style={({ pressed }) => [
                  styles.step,
                  pressed && styles.pressed,
                ]}
              >
                <View style={styles.icon}>
                  <Icon
                    size={18}
                    color={done ? colors.success : colors.textSecondary}
                  />
                </View>
                <View style={styles.words}>
                  <Text style={[styles.title, done && styles.titleDone]}>
                    {title}
                  </Text>
                  <Text style={styles.line}>{line}</Text>
                </View>
              </Pressable>
            );
          })}
        </View>
      </Unfold>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  bar: {
    borderRadius: 23,
    borderCurve: "continuous",
    overflow: "hidden",
    backgroundColor: colors.surface,
  },
  head: {
    flexDirection: "row",
    alignItems: "center",
    gap: 12,
    minHeight: 46,
    paddingLeft: 17,
    paddingRight: 15,
  },
  name: { color: colors.text, fontFamily: fonts.medium, fontSize: 14.5 },
  progress: { flex: 1, flexDirection: "row", gap: 4 },
  part: {
    flex: 1,
    height: 4,
    borderRadius: 2,
    backgroundColor: colors.hairlineStrong,
  },
  partDone: { backgroundColor: colors.contrast },
  count: {
    color: colors.textMuted,
    fontFamily: fonts.medium,
    fontSize: 13,
    fontVariant: ["tabular-nums"],
  },
  steps: { paddingHorizontal: 9, paddingBottom: 9 },
  step: { flexDirection: "row", gap: 12, padding: 9, minHeight: 50 },
  pressed: { opacity: 0.6 },
  icon: { paddingTop: 2 },
  words: { flex: 1 },
  title: {
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 15,
    lineHeight: 20,
  },
  titleDone: { color: colors.textSecondary },
  line: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 13.5,
    lineHeight: 18,
  },
}));

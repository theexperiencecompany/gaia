import { Image } from "expo-image";
import { useEffect, useEffectEvent } from "react";
import { Pressable, StyleSheet, Text } from "react-native";
import Animated, {
  FadeIn,
  FadeInDown,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { colors, fonts } from "@/ui/theme";
import { EASE_OUT, useMotion } from "../motion";

const SHOWN_MS = 1500;
const LEAVES_MS = 450;
const MARK = 76;

interface OnboardingIntroProps {
  /** On its way out: the conversation starts under it. */
  isLeaving: boolean;
  onLeave: () => void;
  onGone: () => void;
}

/** GAIA's mark and a hello over the sign-in picture, for someone brand new. A tap hurries it. */
export function OnboardingIntro({
  isLeaving,
  onLeave,
  onGone,
}: OnboardingIntroProps) {
  const { isStill, slowness } = useMotion();
  const leave = useEffectEvent(onLeave);
  const finish = useEffectEvent(onGone);
  const shown = useSharedValue(1);

  useEffect(() => {
    if (isLeaving) return;
    const timer = setTimeout(leave, isStill ? 0 : SHOWN_MS * slowness);
    return () => clearTimeout(timer);
  }, [isLeaving, isStill, slowness]);
  useEffect(() => {
    if (!isLeaving) return;
    const duration = isStill ? 0 : LEAVES_MS * slowness;
    shown.set(withTiming(0, { duration, easing: EASE_OUT }));
    const timer = setTimeout(finish, duration);
    return () => clearTimeout(timer);
  }, [isLeaving, isStill, shown, slowness]);
  const style = useAnimatedStyle(() => ({ opacity: shown.get() }));

  return (
    <Animated.View
      pointerEvents={isLeaving ? "none" : "auto"}
      style={[StyleSheet.absoluteFill, styles.ground, style]}
    >
      <Image
        source={require("@/assets/images/login-bands.jpg")}
        style={StyleSheet.absoluteFill}
        contentFit="cover"
      />
      <Pressable
        testID="onboarding-intro"
        accessibilityRole="button"
        accessibilityLabel="Welcome to GAIA"
        accessibilityHint="Skips to the first question"
        onPress={onLeave}
        style={styles.hello}
      >
        <Animated.View entering={FadeIn.duration(500 * slowness)}>
          <Image
            source={require("@/assets/icons/gaialogo-mark.png")}
            style={styles.mark}
            contentFit="contain"
          />
        </Animated.View>
        <Animated.View
          entering={FadeInDown.delay(140 * slowness).duration(600 * slowness)}
        >
          <Text style={styles.title} maxFontSizeMultiplier={1.4}>
            Welcome to GAIA
          </Text>
        </Animated.View>
      </Pressable>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  ground: { backgroundColor: colors.bg },
  hello: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    gap: 36,
    paddingHorizontal: 32,
  },
  mark: { width: MARK, height: MARK },
  title: {
    color: "#ffffff",
    fontFamily: fonts.bold,
    fontSize: 38,
    lineHeight: 46,
    letterSpacing: -1.1,
    textAlign: "center",
  },
});

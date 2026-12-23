import { Image } from "expo-image";
import { useEffect, useEffectEvent } from "react";
import { Pressable, StyleSheet, Text, useWindowDimensions } from "react-native";
import Animated, {
  FadeIn,
  FadeInDown,
  interpolate,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { colors, fonts } from "@/ui/theme";
import { SETTLE, useRehearsal } from "../motion";
import { HEADER_MARK } from "./OnboardingHeader";

const SHOWN_MS = 1500;
const LEAVES_MS = 520;
const MARK = 76;
/** The header's mark sits this far under the safe area. */
const HEADER_MARK_CENTRE = 4 + 22 - 6;

interface OnboardingIntroProps {
  /** The picture is on its way out: the conversation starts under it. */
  isLeaving: boolean;
  onLeave: () => void;
  onGone: () => void;
}

/** GAIA's mark over the sign-in picture; it settles into the header as the picture goes. A tap hurries it. */
export function OnboardingIntro({
  isLeaving,
  onLeave,
  onGone,
}: OnboardingIntroProps) {
  const isStill = useReducedMotion();
  const { slowness } = useRehearsal();
  const { height } = useWindowDimensions();
  const { top } = useSafeAreaInsets();
  const leave = useEffectEvent(onLeave);
  const finish = useEffectEvent(onGone);
  const left = useSharedValue(0);

  useEffect(() => {
    if (isLeaving) return;
    const timer = setTimeout(leave, isStill ? 0 : SHOWN_MS * slowness);
    return () => clearTimeout(timer);
  }, [isLeaving, isStill, slowness]);
  useEffect(() => {
    if (!isLeaving) return;
    const ms = isStill ? 0 : LEAVES_MS * slowness;
    left.set(withTiming(1, { duration: ms, easing: SETTLE }));
    const timer = setTimeout(finish, ms);
    return () => clearTimeout(timer);
  }, [isLeaving, isStill, left, slowness]);

  const from = height / 2 - MARK;
  const to = top + HEADER_MARK_CENTRE;
  const picture = useAnimatedStyle(() => ({
    opacity: interpolate(left.get(), [0, 0.8], [1, 0], "clamp"),
  }));
  const words = useAnimatedStyle(() => ({
    opacity: interpolate(left.get(), [0, 0.35], [1, 0], "clamp"),
    transform: [{ translateY: left.get() * -24 }],
  }));
  const mark = useAnimatedStyle(() => ({
    transform: [
      { translateY: interpolate(left.get(), [0, 1], [from, to]) - MARK / 2 },
      { scale: interpolate(left.get(), [0, 1], [1, HEADER_MARK / MARK]) },
    ],
  }));

  return (
    <Pressable
      testID="onboarding-intro"
      accessibilityRole="button"
      accessibilityLabel="Welcome to GAIA"
      accessibilityHint="Skips to the first question"
      disabled={isLeaving}
      pointerEvents={isLeaving ? "none" : "auto"}
      onPress={onLeave}
      style={StyleSheet.absoluteFill}
    >
      <Animated.View style={[StyleSheet.absoluteFill, styles.ground, picture]}>
        <Image
          source={require("@/assets/images/login-bands.jpg")}
          style={StyleSheet.absoluteFill}
          contentFit="cover"
        />
      </Animated.View>
      <Animated.View style={[styles.mark, mark]}>
        <Animated.View entering={FadeIn.duration(500 * slowness)}>
          <Image
            source={require("@/assets/icons/gaialogo-mark.png")}
            style={styles.markImage}
            contentFit="contain"
          />
        </Animated.View>
      </Animated.View>
      <Animated.View style={[styles.words, { top: height / 2 }, words]}>
        <Animated.View
          entering={FadeInDown.delay(140 * slowness).duration(600 * slowness)}
        >
          <Text style={styles.title} maxFontSizeMultiplier={1.4}>
            Welcome to GAIA
          </Text>
        </Animated.View>
      </Animated.View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  ground: { backgroundColor: colors.bg },
  mark: { position: "absolute", top: 0, alignSelf: "center" },
  markImage: { width: MARK, height: MARK },
  words: { position: "absolute", left: 32, right: 32 },
  title: {
    color: "#ffffff",
    fontFamily: fonts.bold,
    fontSize: 38,
    lineHeight: 46,
    letterSpacing: -1.1,
    textAlign: "center",
  },
});

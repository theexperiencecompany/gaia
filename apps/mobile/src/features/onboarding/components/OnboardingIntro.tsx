import { Image } from "expo-image";
import { useEffect, useEffectEvent } from "react";
import { Pressable, StyleSheet, Text } from "react-native";
import Animated, {
  interpolate,
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { scheduleOnRN } from "react-native-worklets";
import { fonts, themedStyles, useThemeName } from "@/ui/theme";
import { RISE, useMotion } from "../motion";

const SHOWN_MS = 1500;
const MARK = 76;
/** Night on a dark phone, day on a light one. */
const BANDS = {
  dark: require("@/assets/images/login-bands.jpg"),
  light: require("@/assets/images/welcome-bands-light.jpg"),
} as const;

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
  const styles = useStyles();
  const theme = useThemeName();
  const { isStill, slowness, travel } = useMotion();
  const leave = useEffectEvent(onLeave);
  const finish = useEffectEvent(onGone);
  const ground = useSharedValue(1);
  const hello = useSharedValue(0);

  useEffect(() => {
    if (isLeaving) return;
    hello.set(withSpring(1, travel));
    const timer = setTimeout(leave, isStill ? 0 : SHOWN_MS * slowness);
    return () => clearTimeout(timer);
  }, [isLeaving, isStill, slowness, hello, travel]);
  useEffect(() => {
    if (!isLeaving) return;
    const gone = () => finish();
    ground.set(
      withSpring(0, travel, (isDone) => {
        if (isDone) scheduleOnRN(gone);
      }),
    );
  }, [isLeaving, ground, travel]);
  const groundStyle = useAnimatedStyle(() => ({ opacity: ground.get() }));
  const helloStyle = useAnimatedStyle(() => ({
    opacity: hello.get(),
    transform: [{ translateY: interpolate(hello.get(), [0, 1], [RISE, 0]) }],
  }));

  return (
    <Animated.View
      pointerEvents={isLeaving ? "none" : "auto"}
      style={[StyleSheet.absoluteFill, styles.ground, groundStyle]}
    >
      <Image
        source={BANDS[theme]}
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
        <Animated.View style={[styles.words, helloStyle]}>
          <Image
            source={require("@/assets/icons/gaialogo-mark.png")}
            style={styles.mark}
            contentFit="contain"
          />
          <Text style={styles.title} maxFontSizeMultiplier={1.4}>
            Welcome to GAIA
          </Text>
        </Animated.View>
      </Pressable>
    </Animated.View>
  );
}

const useStyles = themedStyles((colors) => ({
  ground: { backgroundColor: colors.bg },
  hello: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 32,
  },
  words: { alignItems: "center", gap: 36 },
  mark: { width: MARK, height: MARK },
  title: {
    color: colors.text,
    fontFamily: fonts.bold,
    fontSize: 38,
    lineHeight: 46,
    letterSpacing: -1.1,
    textAlign: "center",
  },
}));

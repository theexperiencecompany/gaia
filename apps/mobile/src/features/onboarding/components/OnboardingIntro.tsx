import { Image } from "expo-image";
import { useEffect, useEffectEvent } from "react";
import { Pressable, StyleSheet, View } from "react-native";
import Animated, {
  FadeIn,
  FadeInDown,
  useReducedMotion,
} from "react-native-reanimated";
import { fonts } from "@/ui/theme";

const INTRO_MS = 2000;

/** One line over the sign-in picture, for someone brand new. A tap anywhere skips it. */
export function OnboardingIntro({ onDone }: { onDone: () => void }) {
  const isStill = useReducedMotion();
  const finish = useEffectEvent(onDone);
  useEffect(() => {
    const timer = setTimeout(finish, isStill ? 0 : INTRO_MS);
    return () => clearTimeout(timer);
  }, [isStill]);

  return (
    <Pressable
      testID="onboarding-intro"
      accessibilityRole="button"
      accessibilityLabel="Welcome to GAIA"
      accessibilityHint="Skips to the first question"
      onPress={onDone}
      style={styles.root}
    >
      <Animated.View
        entering={FadeIn.duration(600)}
        style={StyleSheet.absoluteFill}
      >
        <Image
          source={require("@/assets/images/login-bands.jpg")}
          style={StyleSheet.absoluteFill}
          contentFit="cover"
        />
        <View style={[StyleSheet.absoluteFill, styles.dim]} />
      </Animated.View>
      <Animated.Text
        entering={FadeInDown.delay(150).duration(700)}
        style={styles.title}
      >
        Welcome to GAIA
      </Animated.Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  root: {
    flex: 1,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 32,
    backgroundColor: "#000000",
  },
  dim: { backgroundColor: "rgba(0,0,0,0.35)" },
  title: {
    color: "#ffffff",
    fontFamily: fonts.bold,
    fontSize: 40,
    lineHeight: 46,
    letterSpacing: -1.2,
    textAlign: "center",
  },
});

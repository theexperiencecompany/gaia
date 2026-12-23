import { useEffect } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  interpolateColor,
  useAnimatedStyle,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import { MoreHorizontalIcon } from "@/components/icons";
import { BackButton } from "@/ui/BackButton";
import { FloatingHeader } from "@/ui/FloatingHeader";
import { GlassSurface } from "@/ui/glass";
import { SystemMenu } from "@/ui/SystemMenu";
import { colors } from "@/ui/theme";
import { SETTLE, useMotion } from "../motion";

/** The three questions, the plan, the first chat. */
export const STEPS = ["job", "needs", "source", "plan", "chat"] as const;
const SIDE = 44;
const HEIGHT = 4;
const WIDTH = { other: 22, current: 38 };
const TO_COME = "rgba(255,255,255,0.14)";
const UNDER_WAY = "rgba(0,187,255,0.42)";

interface StepProps {
  place: "done" | "current" | "toCome";
  /** How much of the current one is answered. */
  share: number;
}

/** Done is full; the one they are on is longer, lit, and fills as they answer; the rest wait. */
function Step({ place, share }: StepProps) {
  const { isStill, slowness } = useMotion();
  const lit = place === "toCome" ? 0 : 1;
  const width = place === "current" ? WIDTH.current : WIDTH.other;
  const filled = place === "done" ? 1 : place === "current" ? share : 0;
  const light = useSharedValue(lit);
  const length = useSharedValue(width);
  const fill = useSharedValue(filled);
  useEffect(() => {
    const move = (to: number) =>
      withTiming(to, {
        duration: isStill ? 0 : 420 * slowness,
        easing: SETTLE,
      });
    light.set(move(lit));
    length.set(move(width));
    fill.set(move(filled));
  }, [light, length, fill, lit, width, filled, isStill, slowness]);
  const track = useAnimatedStyle(() => ({
    width: length.get(),
    backgroundColor: interpolateColor(
      light.get(),
      [0, 1],
      [TO_COME, UNDER_WAY],
    ),
  }));
  const answered = useAnimatedStyle(() => ({
    width: length.get() * fill.get(),
  }));
  return (
    <Animated.View style={[styles.step, track]}>
      <Animated.View style={[styles.answered, answered]} />
    </Animated.View>
  );
}

interface OnboardingHeaderProps {
  email: string;
  /** Whole steps behind them, and how much of this one is answered. */
  progress: number;
  onBack?: () => void;
  onContactSupport: () => void;
  onSignOut: () => void;
}

/** Over the conversation: the way back, how far along, and the menu. */
export function OnboardingHeader({
  email,
  progress,
  onBack,
  onContactSupport,
  onSignOut,
}: OnboardingHeaderProps) {
  const current = Math.min(Math.floor(progress), STEPS.length);
  return (
    <FloatingHeader>
      <View style={styles.side}>
        {onBack ? (
          <BackButton testID="onboarding-back" onPress={onBack} />
        ) : null}
      </View>
      <View
        style={styles.steps}
        accessible
        accessibilityRole="progressbar"
        accessibilityLabel={`Step ${Math.min(current + 1, STEPS.length)} of ${STEPS.length}`}
      >
        {STEPS.map((name, index) => (
          <Step
            key={name}
            place={
              index < current
                ? "done"
                : index === current
                  ? "current"
                  : "toCome"
            }
            share={progress - current}
          />
        ))}
      </View>
      <View style={styles.side}>
        <SystemMenu
          accessibilityLabel="More"
          trigger={
            <GlassSurface interactive style={styles.more}>
              <MoreHorizontalIcon size={20} color={colors.text} />
            </GlassSurface>
          }
          header={{
            title: "Signed in as",
            subtitle: email,
            onPress: () => undefined,
          }}
          sections={[
            {
              id: "help",
              items: [
                {
                  label: "Contact support",
                  icon: "CustomerService01Icon",
                  onPress: onContactSupport,
                },
              ],
            },
            {
              id: "account",
              items: [
                {
                  label: "Sign out",
                  icon: "Logout02Icon",
                  isDanger: true,
                  onPress: onSignOut,
                },
              ],
            },
          ]}
        />
      </View>
    </FloatingHeader>
  );
}

const styles = StyleSheet.create({
  side: { width: SIDE, height: SIDE },
  steps: {
    flex: 1,
    height: SIDE,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 6,
  },
  step: { height: HEIGHT, borderRadius: HEIGHT / 2, overflow: "hidden" },
  answered: {
    height: HEIGHT,
    borderRadius: HEIGHT / 2,
    backgroundColor: colors.accent,
  },
  more: {
    width: SIDE,
    height: SIDE,
    borderRadius: SIDE / 2,
    alignItems: "center",
    justifyContent: "center",
  },
});

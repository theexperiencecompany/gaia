import { Image } from "expo-image";
import { useEffect } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import type { UserProfile } from "@/lib/session";
import { BackButton } from "@/ui/BackButton";
import { FloatingHeader } from "@/ui/FloatingHeader";
import { PersonAvatar } from "@/ui/PersonAvatar";
import { SystemMenu } from "@/ui/SystemMenu";
import { colors } from "@/ui/theme";
import { SETTLE, useRehearsal } from "../motion";

/** The three questions, the plan, the first chat. */
export const STEPS = ["job", "needs", "source", "plan", "chat"] as const;
export const HEADER_MARK = 20;
const SIDE = 44;
const SEGMENT = { width: 30, height: 4 };

/** Fills to `done` of the way, from the left. */
function Segment({ done }: { done: number }) {
  const isStill = useReducedMotion();
  const { slowness } = useRehearsal();
  const filled = useSharedValue(done);
  useEffect(() => {
    filled.set(
      isStill
        ? done
        : withTiming(done, { duration: 420 * slowness, easing: SETTLE }),
    );
  }, [done, filled, isStill, slowness]);
  const style = useAnimatedStyle(() => ({
    transform: [{ translateX: (filled.get() - 1) * SEGMENT.width }],
  }));
  return (
    <View style={styles.segment}>
      <Animated.View style={[styles.fill, style]} />
    </View>
  );
}

interface OnboardingHeaderProps {
  user: UserProfile;
  /** Whole steps behind them, and how far into this one they are. */
  progress: number;
  /** Hidden while the intro is still carrying it here. */
  hasMark: boolean;
  onBack?: () => void;
  onSignOut: () => void;
}

/** Over the conversation: the way back, how far along, and who is signed in. */
export function OnboardingHeader({
  user,
  progress,
  hasMark,
  onBack,
  onSignOut,
}: OnboardingHeaderProps) {
  const step = Math.min(Math.floor(progress) + 1, STEPS.length);
  return (
    <FloatingHeader>
      <View style={styles.side}>
        {onBack ? (
          <BackButton testID="onboarding-back" onPress={onBack} />
        ) : null}
      </View>
      <View
        style={styles.middle}
        accessible
        accessibilityRole="progressbar"
        accessibilityLabel={`Step ${step} of ${STEPS.length}`}
      >
        <Image
          source={require("@/assets/icons/gaialogo-mark.png")}
          style={[styles.mark, { opacity: hasMark ? 1 : 0 }]}
          contentFit="contain"
        />
        <View style={styles.steps}>
          {STEPS.map((name, index) => (
            <Segment
              key={name}
              done={Math.min(1, Math.max(0, progress - index))}
            />
          ))}
        </View>
      </View>
      <View style={styles.side}>
        <SystemMenu
          accessibilityLabel="Your account"
          trigger={<PersonAvatar user={user} />}
          header={{
            title: "Signed in as",
            subtitle: user.email,
            onPress: () => undefined,
          }}
          sections={[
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
  middle: {
    flex: 1,
    height: SIDE,
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  mark: { width: HEADER_MARK, height: HEADER_MARK },
  steps: { flexDirection: "row", gap: 5 },
  segment: {
    ...SEGMENT,
    borderRadius: SEGMENT.height / 2,
    overflow: "hidden",
    backgroundColor: colors.surfaceStrong,
  },
  fill: { ...SEGMENT, backgroundColor: colors.accent },
});

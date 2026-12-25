import { useLayoutEffect } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { MoreHorizontalIcon } from "@/components/icons";
import { BackButton } from "@/ui/BackButton";
import { GlassSurface } from "@/ui/glass";
import { SystemMenu } from "@/ui/SystemMenu";
import { themedStyles, useColors } from "@/ui/theme";
import { useMotion } from "../motion";
import { ORDER, PROGRESS_STEPS } from "../steps";

const SIDE = 44;
const HEIGHT = 4;

/** One step of the way: it fills once the person is on it. */
function Bar({ isFilled }: { isFilled: boolean }) {
  const { travel } = useMotion();
  const styles = useStyles();
  const share = isFilled ? 1 : 0;
  const filled = useSharedValue(share);
  useLayoutEffect(() => {
    filled.set(withSpring(share, travel));
  }, [filled, share, travel]);
  const style = useAnimatedStyle(() => ({
    transform: [{ scaleX: filled.get() }],
  }));
  return (
    <View style={styles.bar}>
      <Animated.View style={[styles.fill, style]} />
    </View>
  );
}

interface OnboardingHeaderProps {
  email: string;
  /** The step they are on, counted from one; none on hello. */
  progress: number;
  /** Only how far along: the step has buttons of its own up here. */
  isBare: boolean;
  onBack?: () => void;
  onContactSupport: () => void;
  onSignOut: () => void;
}

/** Over every step: how far along, the way back, and the menu. */
export function OnboardingHeader({
  email,
  progress,
  isBare,
  onBack,
  onContactSupport,
  onSignOut,
}: OnboardingHeaderProps) {
  const { top } = useSafeAreaInsets();
  const colors = useColors();
  const styles = useStyles();
  return (
    <View
      pointerEvents="box-none"
      style={[styles.header, { paddingTop: top + 5 }]}
    >
      <View
        style={[styles.bars, progress === 0 && styles.hidden]}
        accessible
        accessibilityRole="progressbar"
        accessibilityLabel={`Step ${progress} of ${PROGRESS_STEPS}`}
        accessibilityElementsHidden={progress === 0}
      >
        {ORDER.slice(1).map((step, index) => (
          <Bar key={step} isFilled={index < progress} />
        ))}
      </View>
      {isBare ? null : (
        <View style={styles.row} pointerEvents="box-none">
          <View style={styles.side}>
            {onBack ? (
              <BackButton testID="onboarding-back" onPress={onBack} />
            ) : null}
          </View>
          <SystemMenu
            accessibilityLabel="More"
            trigger={
              <GlassSurface interactive style={shapes.more}>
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
      )}
    </View>
  );
}

const shapes = StyleSheet.create({
  more: {
    width: SIDE,
    height: SIDE,
    borderRadius: SIDE / 2,
    alignItems: "center",
    justifyContent: "center",
  },
});

const useStyles = themedStyles((colors) => ({
  header: { position: "absolute", top: 0, left: 0, right: 0, gap: 10 },
  bars: { flexDirection: "row", gap: 6, paddingHorizontal: 20 },
  hidden: { opacity: 0 },
  bar: {
    flex: 1,
    height: HEIGHT,
    borderRadius: HEIGHT / 2,
    backgroundColor: colors.control,
    overflow: "hidden",
  },
  fill: {
    flex: 1,
    borderRadius: HEIGHT / 2,
    backgroundColor: colors.contrast,
    transformOrigin: "left",
  },
  row: {
    flexDirection: "row",
    justifyContent: "space-between",
    paddingHorizontal: 12,
  },
  side: { width: SIDE, height: SIDE },
}));

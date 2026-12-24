import type { MascotLook } from "@gaia/shared/mascot/options";
import { useLayoutEffect, useSyncExternalStore } from "react";
import { StyleSheet } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { Mascot } from "@/features/mascot/components/Mascot";
import type { Actor } from "@/features/mascot/lib/actor";
import type { Place } from "../gaia-places";
import { useMotion } from "../motion";

/** Drawn as large as it ever gets here and scaled from there, so it is sharp and never drawn again. */
const DRAWN_PT = 240;

interface OnboardingGaiaProps {
  look: MascotLook;
  actor: Actor;
  place: Place;
}

/** The one GAIA of onboarding: it stays while the steps change under it, and only moves. */
export function OnboardingGaia({ look, actor, place }: OnboardingGaiaProps) {
  const { travel } = useMotion();
  const { activity, gaze } = useSyncExternalStore(
    actor.subscribe,
    actor.current,
  );
  const x = useSharedValue(place.x);
  const y = useSharedValue(place.y);
  const scale = useSharedValue(place.size / DRAWN_PT);
  useLayoutEffect(() => {
    x.set(withSpring(place.x, travel));
    y.set(withSpring(place.y, travel));
    scale.set(withSpring(place.size / DRAWN_PT, travel));
  }, [x, y, scale, place.x, place.y, place.size, travel]);
  const style = useAnimatedStyle(() => ({
    transform: [
      { translateX: x.get() },
      { translateY: y.get() },
      { scale: scale.get() },
    ],
  }));
  return (
    <Animated.View pointerEvents="box-none" style={[styles.gaia, style]}>
      <Mascot
        testID="onboarding-gaia"
        label="GAIA"
        look={look}
        size={DRAWN_PT}
        isAlive
        isTouchable
        activity={activity}
        gaze={gaze}
      />
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  gaia: {
    position: "absolute",
    left: -DRAWN_PT / 2,
    top: -DRAWN_PT / 2,
    width: DRAWN_PT,
    height: DRAWN_PT,
  },
});

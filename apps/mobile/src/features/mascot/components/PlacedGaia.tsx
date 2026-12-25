import type { MascotLook } from "@gaia/shared/mascot/options";
import { useLayoutEffect, useSyncExternalStore } from "react";
import { StyleSheet } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  type WithSpringConfig,
  withSpring,
} from "react-native-reanimated";
import type { Actor } from "../lib/actor";
import type { Place } from "../place";
import { Mascot } from "./Mascot";

/** Drawn as large as it ever gets and scaled from there, so it is sharp and never drawn again. */
const DRAWN_PT = 240;

interface PlacedGaiaProps {
  testID?: string;
  look: MascotLook;
  actor: Actor;
  place: Place;
  /** How it goes to another place. */
  travel: WithSpringConfig;
}

/** One GAIA for a whole screen: it stays while what is under it changes, and only moves. */
export function PlacedGaia({
  testID,
  look,
  actor,
  place,
  travel,
}: PlacedGaiaProps) {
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
        testID={testID}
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

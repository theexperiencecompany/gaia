import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { useRef, useState, useSyncExternalStore } from "react";
import { StyleSheet } from "react-native";
import Animated, {
  type SharedValue,
  useAnimatedStyle,
} from "react-native-reanimated";
import { Mascot } from "@/features/mascot/components/Mascot";
import type { Gaze } from "@/features/mascot/components/MascotCanvas";
import type { Actor } from "@/features/mascot/lib/actor";
import { haptics } from "@/ui/haptics";
import type { Pose } from "../hooks/useOpening";
import { playTouch } from "../lib/sound";

/** Notes of the quick touches, one up from the other. */
const NOTES = [0, 2, 5, 7, 9] as const;
const QUICK_MS = 900;
const TOUCH_VOLUME = 0.4;

interface LaunchGaiaProps {
  actor: Actor;
  pose: SharedValue<Pose>;
  eyes: SharedValue<Gaze>;
  /** The ball at its largest, which is how it is drawn. */
  size: number;
  isMoving: boolean;
  /** Whether it sits there to be touched. */
  isSitting: boolean;
  onHop: () => void;
}

/** GAIA in the opening: where the picture says it is, pressed flat about its foot when it lands. */
export function LaunchGaia({
  actor,
  pose,
  eyes,
  size,
  isMoving,
  isSitting,
  onHop,
}: LaunchGaiaProps) {
  const { activity } = useSyncExternalStore(actor.subscribe, actor.current);
  const style = useAnimatedStyle(() => {
    const { x, y, d, show, squash } = pose.get();
    const scale = d / size;
    return {
      opacity: Math.max(0, Math.min(1, show)),
      transform: [
        { translateX: x - size / 2 },
        { translateY: y - size / 2 + (d / 2) * squash },
        { scaleX: Math.max(0.001, scale * (1 + squash * 0.8)) },
        { scaleY: Math.max(0.001, scale * (1 - squash)) },
      ],
    };
  });

  const touches = useRef(0);
  const calm = useRef<ReturnType<typeof setTimeout>>(undefined);
  // With one touch more its own file would have it spin, which looks broken. It still hops.
  const [hasEnough, setHasEnough] = useState(false);
  const canTouch = isMoving && isSitting;
  const touch = () => {
    if (!canTouch) return;
    clearTimeout(calm.current);
    calm.current = setTimeout(() => {
      touches.current = 0;
      setHasEnough(false);
    }, QUICK_MS);
    const note = NOTES[Math.min(touches.current, NOTES.length - 1)];
    touches.current++;
    if (touches.current === NOTES.length) setHasEnough(true);
    playTouch("tap", note, TOUCH_VOLUME);
    haptics.tap();
    onHop();
  };

  return (
    <Animated.View
      pointerEvents={canTouch ? "auto" : "none"}
      onTouchStart={touch}
      testID="first-launch-gaia"
      style={[
        styles.gaia,
        { width: size, height: size, borderRadius: size / 2 },
        style,
      ]}
    >
      <Mascot
        label="GAIA"
        look={DEFAULT_MASCOT}
        size={size}
        isAlive={isMoving}
        isTouchable={canTouch && !hasEnough}
        activity={activity}
        eyes={eyes}
      />
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  gaia: { position: "absolute", left: 0, top: 0 },
});

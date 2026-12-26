import type { Gaze } from "@gaia/shared/mascot/act.types";
import type { MascotLook } from "@gaia/shared/mascot/options";
import type { MascotActivity } from "@gaia/shared/mascot/state";
import { useEffect, useState } from "react";
import { type StyleProp, View, type ViewStyle } from "react-native";
import { type SharedValue, useReducedMotion } from "react-native-reanimated";
import { MascotCanvas } from "./MascotCanvas";
import { MascotStill } from "./MascotStill";

const RESTING: MascotActivity = { state: "idle" };
/** The still leaves once the first frames are up over it, so there is never a gap between the two. */
const STILL_LINGERS_MS = 100;

interface MascotProps {
  look: MascotLook;
  /** The ball's width in points; hats, props and weather reach past it without taking room. */
  size: number;
  /** What a screen reader says it is. */
  label: string;
  /** Whether it moves. A list shows stills. */
  isAlive?: boolean;
  activity?: MascotActivity;
  /** Where it looks; left out, it glances around by itself. */
  gaze?: Gaze;
  /** Its eyes moved by an animation, frame by frame, instead of `gaze`. */
  eyes?: SharedValue<Gaze>;
  isTouchable?: boolean;
  style?: StyleProp<ViewStyle>;
  testID?: string;
}

/** GAIA in a look: a still from the first frame, then alive in the same place. */
export function Mascot({
  look,
  size,
  label,
  isAlive = false,
  activity = RESTING,
  gaze,
  eyes,
  isTouchable = false,
  style,
  testID,
}: MascotProps) {
  const isCalm = useReducedMotion();
  const moves = isAlive && !isCalm;
  const [isReady, setIsReady] = useState(false);
  const [showsStill, setShowsStill] = useState(true);

  // A canvas that comes back starts from nothing, so the still covers it again.
  useEffect(
    () => () => {
      setIsReady(false);
      setShowsStill(true);
    },
    [moves],
  );
  useEffect(() => {
    if (!isReady) return;
    const timer = setTimeout(() => setShowsStill(false), STILL_LINGERS_MS);
    return () => clearTimeout(timer);
  }, [isReady]);

  return (
    <View
      // Beside the ball a touch belongs to what is under it.
      pointerEvents="box-none"
      accessible
      accessibilityRole="image"
      accessibilityLabel={label}
      testID={testID}
      style={[{ width: size, height: size }, style]}
    >
      {showsStill && <MascotStill look={look} size={size} />}
      {moves && (
        <MascotCanvas
          look={look}
          activity={activity}
          gaze={gaze}
          eyes={eyes}
          size={size}
          isTouchable={isTouchable}
          onReady={() => setIsReady(true)}
        />
      )}
    </View>
  );
}

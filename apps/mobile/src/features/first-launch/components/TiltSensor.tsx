import { useEffect, useState } from "react";
import { AppState, Platform } from "react-native";
import {
  SensorType,
  useAnimatedReaction,
  useAnimatedSensor,
  useSharedValue,
} from "react-native-reanimated";
import { type Gravity, isFelt, type Tilt, tiltBetween } from "../lib/tilt";

/** The picture smooths what it is told, so it need not be told every frame. */
const READS_EVERY_MS = 33;
/** Android has gravity point the other way. */
const DOWN = Platform.OS === "android" ? -1 : 1;

interface TiltSensorProps {
  /** Runs on the UI thread. */
  onTilt: (tilt: Tilt) => void;
}

function Sensor({ onTilt }: TiltSensorProps) {
  const { sensor } = useAnimatedSensor(SensorType.GRAVITY, {
    interval: READS_EVERY_MS,
  });
  // However it is held at first is level, so nothing jumps.
  const held = useSharedValue<Gravity | null>(null);
  useAnimatedReaction(
    () => sensor.get(),
    (felt) => {
      if (!isFelt(felt)) return;
      const now = { x: felt.x * DOWN, y: felt.y * DOWN, z: felt.z * DOWN };
      const level = held.get();
      if (level) onTilt(tiltBetween(level, now));
      else held.set(now);
    },
  );
  return null;
}

/** Feels how the phone is tipped, while the app is the one in use. A phone that cannot feel it says nothing. */
export function TiltSensor(props: TiltSensorProps) {
  const [isInUse, setIsInUse] = useState(true);
  useEffect(() => {
    const listener = AppState.addEventListener("change", (state) =>
      setIsInUse(state === "active"),
    );
    return () => listener.remove();
  }, []);
  return isInUse ? <Sensor {...props} /> : null;
}

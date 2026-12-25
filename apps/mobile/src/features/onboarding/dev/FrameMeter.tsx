import { useEffect, useRef } from "react";
import { Alert, Pressable, Text } from "react-native";
import { useFrameCallback, useSharedValue } from "react-native-reanimated";
import { fonts, themedStyles } from "@/ui/theme";

/** A frame this many times longer than the usual one is a drop. */
const DROP = 1.6;

interface Frame {
  at: number;
  ms: number;
}

function reportOf(frames: readonly Frame[], stalls: readonly Frame[]): string {
  if (frames.length === 0) return "Nothing yet.";
  const usual =
    frames.map(({ ms }) => ms).sort((a, b) => a - b)[
      Math.floor(frames.length / 2)
    ] ?? 0;
  const drops = frames.filter(({ ms }) => ms > usual * DROP);
  return [
    `Usual frame: ${usual.toFixed(1)} ms, over ${frames.length} frames.`,
    ...listed("Longer ones", drops),
    ...listed("JavaScript held up", stalls),
  ].join("\n");
}

/** Longer than this between two turns, and JavaScript was held up by something. */
const STALL_MS = 50;

/** How long JavaScript was kept from its turn, each time that was long enough to notice. */
function useStalls() {
  const stalls = useRef<Frame[]>([]);
  useEffect(() => {
    const began = performance.now();
    let last = began;
    let turn = requestAnimationFrame(function look() {
      const now = performance.now();
      if (now - last > STALL_MS)
        stalls.current.push({ at: now - began, ms: now - last });
      last = now;
      turn = requestAnimationFrame(look);
    });
    return () => cancelAnimationFrame(turn);
  }, []);
  return stalls;
}

const listed = (title: string, frames: readonly Frame[]) => [
  `${title}: ${frames.length}`,
  ...frames.map(
    ({ at, ms }) => `${(at / 1000).toFixed(2)} s: ${ms.toFixed(0)} ms`,
  ),
];

/** The frames this app was given while a preview played, counted from when it opened. */
export function FrameMeter() {
  const styles = useStyles();
  const frames = useSharedValue<Frame[]>([]);
  const stalls = useStalls();
  useFrameCallback(({ timeSincePreviousFrame, timeSinceFirstFrame }) => {
    if (timeSincePreviousFrame === null) return;
    const frame = { at: timeSinceFirstFrame, ms: timeSincePreviousFrame };
    frames.modify((seen) => {
      "worklet";
      seen.push(frame);
      return seen;
    }, false);
  });
  return (
    <Pressable
      accessibilityRole="button"
      onPress={() =>
        Alert.alert("Frames", reportOf(frames.get(), stalls.current))
      }
      style={styles.button}
    >
      <Text style={styles.label}>Frames</Text>
    </Pressable>
  );
}

const useStyles = themedStyles((colors) => ({
  button: { position: "absolute", left: 12, top: "45%", padding: 10 },
  label: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 12 },
}));

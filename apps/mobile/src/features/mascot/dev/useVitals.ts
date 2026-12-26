import { useEffect, useState } from "react";
import { useFrameCallback, useSharedValue } from "react-native-reanimated";
import { mascotNative } from "../../../../modules/mascot";

const EVERY_MS = 1000;
const MB = 1024 * 1024;

export interface Vitals {
  /** Frames the main thread was given in the last second, and the longest wait between two. */
  screenFps: number;
  longestMs: number;
  /** Turns the JavaScript thread took in the last second. */
  jsFps: number;
  memoryMb: number;
}

/** What the phone is doing right now, once a second. */
export function useVitals(): Vitals {
  const frames = useSharedValue(0);
  const longest = useSharedValue(0);
  const [vitals, setVitals] = useState<Vitals>({
    screenFps: 0,
    longestMs: 0,
    jsFps: 0,
    memoryMb: 0,
  });
  useFrameCallback(({ timeSincePreviousFrame }) => {
    frames.set(frames.get() + 1);
    longest.set(Math.max(longest.get(), timeSincePreviousFrame ?? 0));
  });
  useEffect(() => {
    let turns = 0;
    let turn = requestAnimationFrame(function count() {
      turns += 1;
      turn = requestAnimationFrame(count);
    });
    let since = performance.now();
    const timer = setInterval(() => {
      const seconds = (performance.now() - since) / 1000;
      since = performance.now();
      setVitals({
        screenFps: Math.round(frames.get() / seconds),
        longestMs: Math.round(longest.get()),
        jsFps: Math.round(turns / seconds),
        memoryMb: Math.round(mascotNative.memoryInUse() / MB),
      });
      turns = 0;
      frames.set(0);
      longest.set(0);
    }, EVERY_MS);
    return () => {
      clearInterval(timer);
      cancelAnimationFrame(turn);
    };
  }, [frames, longest]);
  return vitals;
}

import { useEffect, useLayoutEffect, useState } from "react";
import { Keyboard, type KeyboardEventListener } from "react-native";
import type Animated from "react-native-reanimated";
import type { AnimatedRef } from "react-native-reanimated";
import type { FooterSpace } from "@/ui/FloatingFooter";
import { useMotion } from "../motion";
import { RestingThread } from "../resting-thread";
import { useThreadMover } from "./useThreadMover";

interface RestingThreadOptions {
  scrollRef: AnimatedRef<Animated.ScrollView>;
  /** Names the step; a new one always takes the view. */
  stepKey: string;
  headerSpace: number;
  space: FooterSpace;
  reservedFooter: number;
}

/** A conversation that keeps its place: when rows change, the keyboard moves or a finger lets go. */
export function useRestingThread({
  scrollRef,
  stepKey,
  headerSpace,
  space,
  reservedFooter,
}: RestingThreadOptions) {
  const motion = useMotion();
  const mover = useThreadMover(scrollRef, space);
  const [thread] = useState(() => new RestingThread());
  const [readingAt, setReadingAt] = useState<string | null>(null);

  useLayoutEffect(() => {
    thread.surroundWith({
      mover,
      motion,
      headerSpace,
      footerRest: space.rest,
      reservedFooter,
      onReading: (isReading) => setReadingAt(isReading ? stepKey : null),
    });
    thread.takeStep(stepKey);
  }, [thread, mover, motion, headerSpace, space, reservedFooter, stepKey]);

  useEffect(() => {
    const onShow: KeyboardEventListener = ({ endCoordinates }) =>
      thread.onKeyboard(endCoordinates.height);
    const onHide = () => thread.onKeyboard(0);
    // Android has no "will"; where both come, the second finds nothing left to do.
    const willShow = Keyboard.addListener("keyboardWillShow", onShow);
    const didShow = Keyboard.addListener("keyboardDidShow", onShow);
    const willHide = Keyboard.addListener("keyboardWillHide", onHide);
    const didHide = Keyboard.addListener("keyboardDidHide", onHide);
    return () => {
      willShow.remove();
      didShow.remove();
      willHide.remove();
      didHide.remove();
    };
  }, [thread]);

  return { thread, mover, isReading: readingAt === stepKey };
}

import type { ReactNode } from "react";
import { useEffect } from "react";
import Animated, {
  Easing,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withTiming,
} from "react-native-reanimated";

const RISES_PT = 8;
const COMES = {
  duration: 850,
  easing: Easing.bezier(0.2, 0, 0, 1),
};

interface ArrivesProps {
  isShown: boolean;
  /** Whether it is simply there. */
  isThere: boolean;
  delay: number;
  onTouchStart?: () => void;
  children: ReactNode;
}

/** Something under the title, coming up into its place after it. */
export function Arrives({
  isShown,
  isThere,
  delay,
  onTouchStart,
  children,
}: ArrivesProps) {
  const come = useSharedValue(isThere ? 1 : 0);
  useEffect(() => {
    if (isShown && !isThere) come.set(withDelay(delay, withTiming(1, COMES)));
  }, [come, isShown, isThere, delay]);
  const style = useAnimatedStyle(() => ({
    opacity: come.get(),
    transform: [{ translateY: (1 - come.get()) * RISES_PT }],
  }));
  return (
    <Animated.View style={style} onTouchStart={onTouchStart}>
      {children}
    </Animated.View>
  );
}

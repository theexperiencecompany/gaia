import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useRef,
} from "react";
import type { View } from "react-native";
import Animated, {
  type SharedValue,
  useAnimatedStyle,
  useDerivedValue,
  useSharedValue,
  withTiming,
} from "react-native-reanimated";
import type { ThreadRowHandle } from "../hooks/useRestingThread";

interface Thread {
  register: (row: ThreadRowHandle) => () => void;
  topOf: (view: View) => number;
  veilLine: SharedValue<number>;
}

export const ThreadContext = createContext<Thread | null>(null);
/** Whether the view may come to rest on the bubbles in here. */
export const CanStartContext = createContext(true);

interface ThreadRowProps {
  /** Answers and links follow a bubble; the view never starts at one. */
  isBubble?: boolean;
  children: ReactNode;
}

/** One thing in the conversation the view can come to rest on, or put out of sight above it. */
export function ThreadRow({ isBubble = true, children }: ThreadRowProps) {
  const thread = useContext(ThreadContext);
  if (!thread) throw new Error("A ThreadRow belongs in a Conversation");
  const { register, topOf, veilLine } = thread;
  const canStart = useContext(CanStartContext) && isBubble;
  const row = useRef<View>(null);
  const top = useSharedValue(Number.POSITIVE_INFINITY);
  useEffect(() => {
    if (!row.current) return;
    return register({ view: row.current, canStart });
  }, [canStart, register]);

  // Under the header at rest means gone, so no words show through it.
  const opacity = useDerivedValue(() =>
    withTiming(top.get() < veilLine.get() - 1 ? 0 : 1, { duration: 240 }),
  );
  const style = useAnimatedStyle(() => ({ opacity: opacity.get() }));
  return (
    <Animated.View
      ref={row}
      style={style}
      onLayout={() => {
        if (row.current) top.set(topOf(row.current));
      }}
    >
      {children}
    </Animated.View>
  );
}

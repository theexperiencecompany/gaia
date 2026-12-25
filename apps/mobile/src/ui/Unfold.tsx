import { type ReactNode, useEffect, useState } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  useAnimatedStyle,
  useSharedValue,
  withSpring,
} from "react-native-reanimated";
import { scheduleOnRN } from "react-native-worklets";

const SPRING = { mass: 1, stiffness: 260, damping: 33 };

interface UnfoldProps {
  isOpen: boolean;
  children: ReactNode;
}

/**
 * Makes room for what it holds by growing to its height, and gives the room back the same way,
 * so what is above or below is pushed along instead of jumping. What is open from the start just is.
 */
export function Unfold({ isOpen, children }: UnfoldProps) {
  const [kept, setKept] = useState<ReactNode>(isOpen ? children : null);
  // While it closes, it still shows what it held.
  if (isOpen && kept !== children) setKept(children);
  const natural = useSharedValue(0);
  const openness = useSharedValue(isOpen ? 1 : 0);

  useEffect(() => {
    const forget = () => setKept(null);
    openness.set(
      withSpring(isOpen ? 1 : 0, SPRING, (isDone) => {
        "worklet";
        if (isDone && !isOpen) scheduleOnRN(forget);
      }),
    );
  }, [isOpen, openness]);

  const style = useAnimatedStyle(() => {
    const share = openness.get();
    return {
      height: share === 1 ? "auto" : natural.get() * Math.max(0, share),
      opacity: share,
    };
  });
  return (
    <Animated.View style={[styles.window, style]}>
      <View
        style={styles.inner}
        onLayout={({ nativeEvent }) => natural.set(nativeEvent.layout.height)}
      >
        {kept}
      </View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  window: { overflow: "hidden" },
  inner: { flexShrink: 0 },
});

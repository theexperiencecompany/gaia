import type { ReactNode } from "react";
import { StyleSheet, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { EdgeFade } from "./EdgeFade";
import { layout } from "./theme";

const FADE_BELOW = 28;
const GAP_ABOVE = 4;
const GAP_BELOW = 18;

/** Where a thread's first row starts, so it clears the header. */
export function useHeaderSpace(): number {
  return useSafeAreaInsets().top + layout.headerHeight + GAP_BELOW;
}

/** The row of round buttons over a thread; the thread fades out beneath it. */
export function FloatingHeader({ children }: { children: ReactNode }) {
  const { top } = useSafeAreaInsets();
  return (
    <View
      pointerEvents="box-none"
      style={[styles.root, { paddingTop: top + GAP_ABOVE }]}
    >
      <EdgeFade edge="top" height={top + layout.headerHeight + FADE_BELOW} />
      {children}
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    position: "absolute",
    top: 0,
    left: 0,
    right: 0,
    zIndex: 20,
    flexDirection: "row",
    alignItems: "flex-start",
    gap: 12,
    paddingHorizontal: layout.gutter,
  },
});

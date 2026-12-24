import type { ReactNode } from "react";
import {
  type LayoutChangeEvent,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { fonts } from "@/ui/theme";
import { UNDER_TITLE } from "../words";
import { Arrives } from "./Arrives";

/** Between the window's side and what is in it. */
export const WINDOW_GUTTER = 20;
/** An iPhone with a home button has less room for air. */
const SHORT_SCREEN = 700;
const AIR = {
  tall: { aboveTitle: 56, aboveActions: 42 },
  short: { aboveTitle: 42, aboveActions: 30 },
};
const UNDER_TITLE_MS = 300;
const ACTIONS_MS = 410;

interface WindowContentProps {
  title: ReactNode;
  isOpen: boolean;
  isThere: boolean;
  /** How much of the window is on the screen; more than that scrolls. */
  height: number;
  screenHeight: number;
  onHeight: (height: number) => void;
  /** They reached for one of the ways in. */
  onReach: () => void;
  children: ReactNode;
}

/** What is in the window: the title, a line under it, and the ways in. */
export function WindowContent({
  title,
  isOpen,
  isThere,
  height,
  screenHeight,
  onHeight,
  onReach,
  children,
}: WindowContentProps) {
  const air = screenHeight < SHORT_SCREEN ? AIR.short : AIR.tall;
  const { bottom } = useSafeAreaInsets();
  const onLayout = ({ nativeEvent }: LayoutChangeEvent) =>
    onHeight(Math.ceil(nativeEvent.layout.height));
  return (
    <ScrollView
      style={{ height }}
      alwaysBounceVertical={false}
      showsVerticalScrollIndicator={false}
    >
      <View
        onLayout={onLayout}
        style={[
          styles.content,
          {
            paddingTop: air.aboveTitle,
            // A home bar brings room of its own.
            paddingBottom: Math.max(bottom, 8) + 8,
          },
        ]}
      >
        {title}
        <Arrives isShown={isOpen} isThere={isThere} delay={UNDER_TITLE_MS}>
          <Text style={styles.under}>{UNDER_TITLE}</Text>
        </Arrives>
        <Arrives
          isShown={isOpen}
          isThere={isThere}
          delay={ACTIONS_MS}
          onTouchStart={onReach}
        >
          <View style={{ marginTop: air.aboveActions }}>{children}</View>
        </Arrives>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { paddingHorizontal: WINDOW_GUTTER },
  under: {
    marginTop: 12,
    color: "#eaf5ff",
    fontFamily: fonts.regular,
    fontSize: 17,
    lineHeight: 24,
    textAlign: "center",
  },
});

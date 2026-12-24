import type { ReactNode } from "react";
import {
  type LayoutChangeEvent,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { fonts } from "@/ui/theme";
import { UNDER_TITLE } from "../words";
import { Arrives } from "./Arrives";

/** Between the window's side and what is in it. */
export const WINDOW_GUTTER = 20;
/** An iPhone with a home button has less room for air. */
const SHORT_SCREEN = 700;
const UNDER_TITLE_MS = 300;
const ACTIONS_MS = 410;

interface WindowContentProps {
  title: ReactNode;
  isOpen: boolean;
  isThere: boolean;
  /** How tall the window can be; more than that scrolls. */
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
  const isShort = screenHeight < SHORT_SCREEN;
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
        style={[styles.content, { paddingTop: isShort ? 38 : 52 }]}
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
          <View style={{ marginTop: isShort ? 18 : 26 }}>{children}</View>
        </Arrives>
      </View>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { paddingHorizontal: WINDOW_GUTTER, paddingBottom: 20 },
  under: {
    marginTop: 12,
    color: "#eaf5ff",
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 23,
    textAlign: "center",
  },
});

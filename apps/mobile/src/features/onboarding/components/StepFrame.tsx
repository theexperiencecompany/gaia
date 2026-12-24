import type { ReactNode } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import Animated from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { fonts, themedStyles } from "@/ui/theme";
import { arrives, fadesOut, useMotion } from "../motion";
import { useStage } from "../stage";

/** iPad reads better in a column than across the glass. */
const MAX_WIDTH = 560;

export interface StepFrameProps {
  titleTop: number;
  title: string;
  /** One big sentence on two lines, instead of a title. */
  isHeadline?: boolean;
  line?: string;
  /** What they answer with, under the title. */
  children?: ReactNode;
  /** The main button, and the quiet way past it. */
  footer?: ReactNode;
}

/** One step: a title under GAIA, what to answer with, and the button at the bottom. It is all there at once. */
export function StepFrame({
  titleTop,
  title,
  isHeadline = false,
  line,
  children,
  footer,
}: StepFrameProps) {
  const motion = useMotion();
  const styles = useStyles();
  const { bottom } = useSafeAreaInsets();
  const { putKeyboardAway } = useStage();
  return (
    <Animated.View
      style={styles.frame}
      exiting={fadesOut(motion)}
      pointerEvents="box-none"
    >
      <ScrollView
        style={styles.scroller}
        contentContainerStyle={styles.content}
        showsVerticalScrollIndicator={false}
        alwaysBounceVertical={false}
        keyboardShouldPersistTaps="handled"
      >
        <Pressable
          accessible={false}
          onPress={putKeyboardAway}
          style={[styles.page, { paddingTop: titleTop }]}
        >
          <Animated.View entering={arrives(motion, 0)}>
            <Text
              accessibilityRole="header"
              numberOfLines={isHeadline ? 2 : 1}
              adjustsFontSizeToFit
              maxFontSizeMultiplier={1.3}
              style={[styles.title, isHeadline && styles.headline]}
            >
              {title}
            </Text>
          </Animated.View>
          {line ? (
            <Animated.View entering={arrives(motion, 1)}>
              <Text style={styles.line}>{line}</Text>
            </Animated.View>
          ) : null}
          {children ? <View style={styles.answers}>{children}</View> : null}
        </Pressable>
      </ScrollView>
      {footer ? (
        <Animated.View
          entering={arrives(motion, 2)}
          style={[styles.footer, { paddingBottom: Math.max(bottom, 12) }]}
        >
          {footer}
        </Animated.View>
      ) : null}
    </Animated.View>
  );
}

const useStyles = themedStyles((colors) => ({
  frame: {
    position: "absolute",
    top: 0,
    bottom: 0,
    width: "100%",
    maxWidth: MAX_WIDTH,
    alignSelf: "center",
  },
  scroller: { flex: 1 },
  content: { flexGrow: 1 },
  page: { flexGrow: 1, paddingHorizontal: 16, paddingBottom: 20 },
  title: {
    color: colors.text,
    fontFamily: fonts.title,
    fontSize: 27,
    lineHeight: 34,
    letterSpacing: -0.8,
    textAlign: "center",
  },
  headline: { fontSize: 32, lineHeight: 37, letterSpacing: -1.1 },
  line: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 22,
    textAlign: "center",
    marginTop: 6,
    paddingHorizontal: 16,
  },
  answers: { marginTop: 24 },
  footer: { paddingHorizontal: 20, gap: 4 },
}));

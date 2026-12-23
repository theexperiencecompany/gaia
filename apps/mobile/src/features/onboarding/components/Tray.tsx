import type { ReactNode } from "react";
import {
  ScrollView,
  StyleSheet,
  useWindowDimensions,
  View,
} from "react-native";
import Animated, {
  FadeInDown,
  useReducedMotion,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";

/** The thread keeps the rest, so the question stays in sight above its answers. */
const MAX_SHARE_OF_SCREEN = 0.55;

interface TrayProps {
  children?: ReactNode;
  /** Buttons that stay put while the answers scroll. */
  footer?: ReactNode;
}

/** The person's side, where the chat box will be a minute later. */
export function Tray({ children, footer }: TrayProps) {
  const { height } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const isStill = useReducedMotion();
  return (
    <Animated.View
      entering={isStill ? undefined : FadeInDown.duration(300)}
      style={[
        styles.tray,
        {
          maxHeight: height * MAX_SHARE_OF_SCREEN,
          paddingBottom: Math.max(insets.bottom, 12),
        },
      ]}
    >
      {children ? (
        <ScrollView
          style={styles.answers}
          contentContainerStyle={styles.answersContent}
          keyboardShouldPersistTaps="handled"
          alwaysBounceVertical={false}
        >
          {children}
        </ScrollView>
      ) : null}
      {footer ? <View style={styles.footer}>{footer}</View> : null}
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  tray: { paddingTop: 8, gap: 12 },
  answers: { flexGrow: 0, flexShrink: 1 },
  answersContent: { paddingHorizontal: 16, paddingVertical: 4, gap: 12 },
  footer: { paddingHorizontal: 16, gap: 10 },
});

import type { ReactNode } from "react";
import type { StyleProp, ViewStyle } from "react-native";
import Animated, {
  FadeIn,
  FadeOut,
  LinearTransition,
  ZoomIn,
} from "react-native-reanimated";
import { Box } from "./elements";

interface CollapseProps {
  isOpen: boolean;
  children: ReactNode;
}

export function Collapse({ isOpen, children }: CollapseProps) {
  return isOpen ? (
    <Animated.View
      entering={FadeIn.duration(200)}
      exiting={FadeOut.duration(200)}
      layout={LinearTransition.duration(200)}
    >
      <Box>{children}</Box>
    </Animated.View>
  ) : null;
}

interface PopInProps {
  /** Its place in the row: each pops in just after the one before. */
  index: number;
  className?: string;
  style?: StyleProp<ViewStyle>;
  children: ReactNode;
}

export function PopIn({ index, className, style, children }: PopInProps) {
  return (
    <Animated.View entering={ZoomIn.delay(index * 70).duration(150)}>
      <Box className={className} style={style}>
        {children}
      </Box>
    </Animated.View>
  );
}

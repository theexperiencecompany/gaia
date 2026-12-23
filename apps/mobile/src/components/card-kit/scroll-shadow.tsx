import type { ReactNode } from "react";
import { ScrollView } from "react-native";
import { Box } from "./elements";

/** Sizes and margins belong to the scroller; the rest to what it holds. */
const FRAME_CLASS = /^(?:max-h|h|w|max-w|m[tbxy]?)-/;

interface ScrollShadowProps {
  className?: string;
  children?: ReactNode;
}

/** A height-capped list that scrolls inside the chat's own scroll. */
export function ScrollShadow({ className, children }: ScrollShadowProps) {
  const classes = (className ?? "").split(/\s+/);
  const frame = classes.filter((name) => FRAME_CLASS.test(name));
  const content = classes.filter((name) => !FRAME_CLASS.test(name));
  return (
    <ScrollView nestedScrollEnabled className={frame.join(" ")}>
      <Box className={content.join(" ")}>{children}</Box>
    </ScrollView>
  );
}

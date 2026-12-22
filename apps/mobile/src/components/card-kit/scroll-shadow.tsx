import type { ReactNode } from "react";
import { ScrollView } from "react-native";
import { Box } from "./elements";

interface ScrollShadowProps {
  className?: string;
  children?: ReactNode;
}

/** A height-capped list that scrolls inside the chat's own scroll. */
export function ScrollShadow({ className, children }: ScrollShadowProps) {
  const classes = (className ?? "").split(/\s+/);
  const frame = classes.filter((name) =>
    /^(?:max-h|h|w|max-w|m[tbxy]?)-/.test(name),
  );
  const content = classes.filter((name) => !frame.includes(name));
  return (
    <ScrollView nestedScrollEnabled className={frame.join(" ")}>
      <Box className={content.join(" ")}>{children}</Box>
    </ScrollView>
  );
}

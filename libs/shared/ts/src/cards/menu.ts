import type { ComponentType } from "react";

/** One entry of a card's "more" menu. */
export interface MenuAction {
  id: string;
  label: string;
  /** What choosing it leads to, when the label alone does not say. */
  hint?: string;
  icon?: ComponentType<{ width?: number; height?: number; color?: string }>;
  /** It takes something away, so it is drawn as a warning. */
  isDestructive?: boolean;
  onPress: () => void;
}
